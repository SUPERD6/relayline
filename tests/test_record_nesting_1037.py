"""#1037 (item 4): a part of a record nested too deep for `json.dumps` to write must not cost the run its final record.
From Python 3.12 the C parser takes a document the encoder then cannot write (the recursion limit of the encoder is
lower than the parser's, even without `indent`), so a model answer parsed fine and `write_record` raised, and the run
had no final `run.json`. The deep value is built here by a loop, not parsed, so the same test holds on a Python that
could parse it and on one that could not: it is deeper than any Python's encoder takes."""
import json
import sys

from ccx import ledger
from test_bad_numbers_1151 import Base, _strict

DEEP = 100_000          # no Python's encoder takes this, whatever its recursion limit
EDGE = 2_000            # between Python 3.11's limit and what Python 3.14 takes: written whole or as a note, never raising


def nested(depth, leaf="x"):
    v = leaf
    for _ in range(depth):
        v = {"a": v}
    return v


def read_back(text):
    """The parsed file, or None when this Python cannot parse it (a record written whole, nested deeper than it parses)."""
    try:
        return json.loads(text)
    except RecursionError:
        return None


def under(v):
    """What the chain of `{"a": ...}` made by `nested` ends in."""
    while isinstance(v, dict):
        v = v["a"]
    return v


class TestWriteRecord(Base):
    def setUp(self):
        super().setUp()
        self.dir = self.p.runs / "r1"
        self.dir.mkdir(parents=True)

    def record(self, extra):
        return {"run_id": "r1", "ts": 1_800_000_000.0, "to": "codex",
                "attempts": [{"agent": "codex", "seconds": 1.5, "usage": {"input_tokens": 10}}],
                "result": {"status": "done", "summary": "s", "extra": extra}}

    def test_a_part_too_deep_to_write_is_a_note_and_the_rest_is_kept(self):
        rec = self.record(nested(DEEP))
        ledger.write_record(self.dir, rec)
        got = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(got["result"]["status"], "done")
        self.assertEqual(got["result"]["summary"], "s")
        self.assertEqual(got["attempts"], rec["attempts"])
        self.assertEqual(got["run_id"], "r1")
        self.assertEqual(under(got["result"]["extra"]), ledger.NESTED_NOTE)     # the deep part ends in the note
        self.assertFalse((self.dir / "run.json.tmp").exists())

    def test_the_record_is_not_changed(self):
        rec = self.record(nested(DEEP))
        ledger.write_record(self.dir, rec)
        self.assertIsInstance(rec["result"]["extra"], dict)       # the caller's record still holds what it held

    def test_a_part_nested_deep_but_writable_is_written_as_it_is(self):
        """A value nested 30 levels is not touched: only a failed write turns anything into a note."""
        rec = self.record(nested(30))
        ledger.write_record(self.dir, rec)
        got = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(got["result"]["extra"], nested(30))

    def test_a_value_the_python_may_or_may_not_write(self):
        """2000 levels: this Python writes it whole or leaves it out as a note; either way the final record is there
        and holds the run's other fields."""
        ledger.write_record(self.dir, self.record(nested(EDGE)))
        text = (self.dir / "run.json").read_text(encoding="utf-8")
        self.assertIn('"run_id": "r1"', text)
        got = read_back(text)
        if got is not None:                    # a Python that cannot parse what it wrote whole: only the text is checked
            self.assertEqual(got["result"]["status"], "done")
            self.assertIn(under(got["result"]["extra"]), (ledger.NESTED_NOTE, "x"))      # clipped, or written whole

    def test_an_integer_too_long_to_write_is_null(self):
        old = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(4300)        # the default; a test run may have set it to 0 (no limit)
        self.addCleanup(sys.set_int_max_str_digits, old)
        rec = self.record(10 ** 5000)           # more digits than Python's default limit (4300) lets json write
        ledger.write_record(self.dir, rec)
        got = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.assertIsNone(got["result"]["extra"])
        self.assertEqual(got["result"]["status"], "done")


class TestLedgerRow(Base):
    def record(self, status):
        return {"run_id": "x", "to": "codex", "ts": 1_800_000_000.0,
                "attempts": [{"agent": "codex", "rung": "codex:gpt-5", "seconds": 1.0,
                              "usage": {"input_tokens": 10, "output_tokens": 5}}],
                "result": {"status": status}}

    def test_a_row_with_a_part_too_deep_still_reaches_the_ledger(self):
        ledger.append(self.p, self.record(nested(DEEP)))
        row = _strict(self.p.ledger.read_text(encoding="utf-8"))[0]
        self.assertEqual(row["run_id"], "x")
        self.assertEqual(row["usage"]["output"], 5)
        self.assertEqual(under(row["status"]), ledger.NESTED_NOTE)

    def test_a_row_without_one_is_the_same_as_before(self):
        ledger.append(self.p, self.record("done"))
        row = _strict(self.p.ledger.read_text(encoding="utf-8"))[0]
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["seconds"], 1.0)
