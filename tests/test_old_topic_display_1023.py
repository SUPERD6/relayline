"""#1023: an old journal record whose topic holds a line break or a ccx marker is shown on one line, marker harmless.

`add` no longer writes such a topic (#1010, #1021), but records written before that stay in the journal as they were.
Fake data in temporary directories only."""
import json
import unittest
from pathlib import Path

from ccx import delegate, memory, project
from ccx.config import paths
from test_ccx import Env

MARK = "<!-- ccx:notes end -->"
BAD_TOPICS = {"U+2028": "a b", "U+2029": "a b", "U+0085": "a\u0085b", "newline": "a\nb", "marker": f"a {MARK} b"}


def rec(seq: int, topic: str, text: str = "the words") -> dict:
    return {"seq": seq, "ts": "2026-01-01T00:00:00", "by": "codex", "topic": topic, "text": text}


def put(f: Path, recs: list[dict]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs).encode("utf-8"))


class TestOldTopicDisplay(Env):
    def check_one_line(self, out: str, name: str, first: str) -> None:
        self.assertNotIn(MARK, out, name)
        line = [ln for ln in out.split("\n") if ln.startswith("- #1 ")]
        self.assertEqual(len(line), 1, (name, out))
        self.assertEqual(len(line[0].splitlines()), 1, (name, line[0]))     # no U+2028 / U+0085 inside it
        self.assertTrue(line[0].endswith(": the words") or "the words" in line[0], line[0])
        self.assertIn(first, line[0])

    def test_format_delta(self):
        for name, topic in BAD_TOPICS.items():
            with self.subTest(name):
                out = memory.format_delta([rec(1, topic)])
                self.check_one_line(out, name, "(codex, a")

    def test_format_delta_normal_is_unchanged(self):
        out = memory.format_delta([rec(1, "api")])
        self.assertEqual(out, "[ccx shared memory: new since your last session]\n- #1 (codex, api): the words")

    def test_project_delta_text(self):
        for name, topic in BAD_TOPICS.items():
            with self.subTest(name):
                put(project.ProjectPaths(self.work).memory / "journal.jsonl", [rec(1, topic)])
                (self.work / ".ccx" / "cursors.json").unlink(missing_ok=True)
                out = project.delta_text(self.work, "claude")
                self.check_one_line(out, name, "(codex, a")

    def test_mem_show(self):
        for name, topic in BAD_TOPICS.items():
            with self.subTest(name):
                p = paths()
                memory.ensure(p)
                put(memory._journal(p), [rec(1, topic)])
                r = self.ccx("mem", "show")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.check_one_line(r.stdout.split("# journal (not yet compacted)")[-1], name, "(codex, a")

    def test_mem_show_normal_is_unchanged(self):
        p = paths()
        memory.ensure(p)
        put(memory._journal(p), [rec(1, "api")])
        r = self.ccx("mem", "show")
        self.assertIn("\n# journal (not yet compacted)\n- #1 (codex, api): the words", r.stdout.replace("\r\n", "\n"))

    def test_brief_notes_for_a_sub_agent(self):
        p = paths()
        memory.ensure(p)
        for name, topic in BAD_TOPICS.items():
            with self.subTest(name):
                put(memory._journal(p), [rec(1, topic, "the words about widgets")])
                out = delegate._brief_notes(p, {}, "codex", "widgets", self.work)
                self.assertNotIn(MARK, out, name)
                self.assertEqual(len(out.splitlines()), 2, (name, out))          # the heading line + one note line

    def test_defang_of_a_marker_topic_is_readable_not_dropped(self):
        out = memory.format_delta([rec(1, f"x <!-- ccx:notes begin seq=1 --> y")])
        self.assertIn("&lt;!-- ccx:notes begin", out)


class TestDropFromSnapshot(Env):
    def snapshot(self, body: str) -> Path:
        p = paths()
        memory.ensure(p)
        p.memory_index.write_bytes(f"# head\n<!-- ccx:notes begin seq=1 -->\n{body}{MARK}\n".encode("utf-8"))
        return p

    def test_ordinary_file_result_is_unchanged(self):
        body = "### api\n- fold me\n- keep me\n\n### other\n- keep too\n"
        p = self.snapshot(body)
        memory._drop_from_snapshot(p, {"fold me"})
        self.assertEqual(p.memory_index.read_bytes().decode("utf-8"),
                         f"# head\n<!-- ccx:notes begin seq=1 -->\n### api\n- keep me\n\n### other\n- keep too\n{MARK}\n")

    def test_a_separator_inside_a_heading_does_not_make_a_note_line(self):
        # an old file: the heading holds U+2028 and its second half looks like a note equal to the one to drop
        body = "### a - fold me\n- fold me\n- keep\n"
        p = self.snapshot(body)
        memory._drop_from_snapshot(p, {"fold me"})
        got = p.memory_index.read_bytes().decode("utf-8")
        self.assertIn("### a - fold me\n", got)             # the heading stays whole
        self.assertNotIn("\n- fold me\n", got)                   # the real note line is gone
        self.assertIn("- keep\n", got)


if __name__ == "__main__":
    unittest.main()
