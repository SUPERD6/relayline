"""#1017: the hand-written quota notes file and the archive log read a file with a non-UTF-8 byte.

Before: `load_notes` (`read_text("utf-8-sig")`, catches only OSError) and `archive._entries` (`read_text("utf-8")`)
raised `UnicodeDecodeError` for one bad byte, so the whole file was unreadable. Now only the line with the byte is a
damaged record (counted in `load_notes`, skipped in `_entries`, its content never printed). A leading BOM is still
accepted. Neither reader writes the file back, so there is no write-back path to keep byte-exact. Fake data in
temporary directories only."""
import json
import tempfile
import unittest
from pathlib import Path

from ccx import archive, daily_quota
from ccx.config import Paths

RAW = b"\xff\xfe"                                  # bytes that are not UTF-8 at all
CUT = "写到一半".encode("utf-8")[:-1]               # a Chinese character, one byte short
BOM = b"\xef\xbb\xbf"


def put(f: Path, data: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def jl(rec: dict) -> bytes:
    return json.dumps(rec).encode("utf-8") + b"\n"


def jl_u(rec: dict) -> bytes:
    """A record written with ensure_ascii=False, so a separator character stays as the character."""
    return json.dumps(rec, ensure_ascii=False).encode("utf-8") + b"\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Paths(Path(self.tmp.name))


def note(i, **kw):
    return {"kind": "wait", "id": f"r{i}", "ts": i, **kw}


class TestLoadNotes(Base):
    def put(self, data: bytes) -> None:
        put(daily_quota.notes_path(self.p), data)

    def ids(self):
        notes, bad = daily_quota.load_notes(self.p)
        return [n["id"] for n in notes], bad

    def test_a_bad_byte_costs_only_its_line(self):
        self.put(jl(note(1)) + b'{"kind": "wait", "id": "r2", "note": "a' + RAW + b'b"}\n' + jl(note(3)))
        self.assertEqual(self.ids(), (["r1", "r3"], 1))

    def test_a_bad_byte_in_the_last_line_without_newline(self):
        self.put(jl(note(1)) + b'{"kind": "wait", "id": "r2", "note": "' + CUT)
        self.assertEqual(self.ids(), (["r1"], 1))

    def test_a_bad_byte_outside_any_string_is_one_bad_line(self):
        self.put(jl(note(1)) + RAW + b"\n" + jl(note(3)))
        self.assertEqual(self.ids(), (["r1", "r3"], 1))

    def test_a_leading_bom_is_still_accepted(self):
        self.put(BOM + jl(note(1)) + jl(note(2)))
        self.assertEqual(self.ids(), (["r1", "r2"], 0))

    def test_a_bom_and_a_bad_byte_together(self):
        self.put(BOM + jl(note(1)) + b'{"kind": "wait", "id": "r2", "note": "' + RAW + b'"}\n' + jl(note(3)))
        self.assertEqual(self.ids(), (["r1", "r3"], 1))

    def test_a_bom_on_a_line_with_a_bad_byte_counts_that_line_only(self):
        self.put(BOM + b'{"kind": "wait", "id": "r1", "note": "' + RAW + b'"}\n' + jl(note(2)))
        self.assertEqual(self.ids(), (["r2"], 1))

    def test_an_ordinary_file_reads_as_before(self):
        self.put(jl(note(1, note="中文 ok")) + b"\n" + b"not json\n" + b"[1]\n" + jl({"kind": "done", "id": "p", "ts": 5}))
        notes, bad = daily_quota.load_notes(self.p)
        self.assertEqual((bad, [n["id"] for n in notes], notes[0]["note"]), (2, ["r1", "p"], "中文 ok"))
        self.assertEqual(notes[1]["_ts"], 5.0)

    def test_a_missing_file_is_empty(self):
        self.assertEqual(daily_quota.load_notes(self.p), ([], 0))

    def test_a_record_with_a_unicode_line_separator_reads_whole(self):
        # `splitlines()` cut such a record in two halves (#1002); `log_lines` cuts at "\n" only
        text = "a" + chr(0x2028) + "b" + chr(0x2029) + "c" + chr(0x85)
        self.put(jl_u(note(1, note=text)) + jl(note(2)))
        notes, bad = daily_quota.load_notes(self.p)
        self.assertEqual((bad, [n["id"] for n in notes], notes[0]["note"]), (0, ["r1", "r2"], text))

    def test_crlf_lines_read_like_lf_lines(self):
        recs = jl(note(1)) + b"not json\n" + jl(note(2))
        self.put(recs)
        lf = daily_quota.load_notes(self.p)
        self.put(recs.replace(b"\n", b"\r\n"))
        self.assertEqual(daily_quota.load_notes(self.p), lf)
        self.assertEqual(([n["id"] for n in lf[0]], lf[1]), (["r1", "r2"], 1))


class TestArchiveEntries(Base):
    def put(self, data: bytes) -> None:
        put(archive._log(self.p), data)

    def runs(self):
        return [e["run_id"] for e in archive._entries(self.p)]

    def test_a_bad_byte_costs_only_its_line(self):
        self.put(jl({"run_id": "a"}) + b'{"run_id": "b", "why": "x' + RAW + b'"}\n' + jl({"run_id": "c"}))
        self.assertEqual(self.runs(), ["a", "c"])
        self.assertEqual(archive.archived_ids(self.p), {"a", "c"})

    def test_a_cut_last_line(self):
        self.put(jl({"run_id": "a"}) + b'{"run_id": "b", "why": "' + CUT)
        self.assertEqual(self.runs(), ["a"])

    def test_an_ordinary_file_reads_as_before(self):
        self.put(jl({"run_id": "a", "why": "after_run"}) + b"\n" + b"junk\n" + jl({"run_id": "a", "restored": True})
                 + jl({"run_id": "中"}))
        self.assertEqual(self.runs(), ["a", "a", "中"])
        self.assertEqual(archive.archived_ids(self.p), {"中"})

    def test_a_missing_file_is_empty(self):
        self.assertEqual(archive._entries(self.p), [])

    def test_a_record_with_a_unicode_line_separator_reads_whole(self):
        text = "a" + chr(0x2028) + "b" + chr(0x2029) + "c" + chr(0x85)
        self.put(jl_u({"run_id": "a", "why": text}) + jl({"run_id": "b"}))
        got = archive._entries(self.p)
        self.assertEqual([(e["run_id"], e.get("why")) for e in got], [("a", text), ("b", None)])

    def test_crlf_lines_read_like_lf_lines(self):
        recs = jl({"run_id": "a"}) + b"junk\n" + jl({"run_id": "b"})
        self.put(recs)
        lf = archive._entries(self.p)
        self.put(recs.replace(b"\n", b"\r\n"))
        self.assertEqual(archive._entries(self.p), lf)
        self.assertEqual([e["run_id"] for e in lf], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
