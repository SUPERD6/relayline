"""#1000: the line-by-line logs besides board / memory (ledger, quota, quota stops, improve list, hook timeouts, lead
cost lines, daily quota notes) read a file with a non-UTF-8 byte or a U+2028 / U+2029 / U+0085 inside a record.

Before: one bad byte made the whole file unreadable (`UnicodeDecodeError`, which `except OSError` does not catch) and
a record with one of the three separators in its text was cut in two halves, neither of them JSON. Now only a line with
a bad byte counts as a damaged record (skipped, its content never printed), a record with a separator reads whole, and
`ledger repair` writes every other line back as the bytes it was. Fake data in temporary directories only."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from ccx import daily_quota, hooktimeout, ledger, ledger_repair, leadcost, quota
from ccx.config import Paths, paths
from test_ccx import Env

RAW = b"\xff\xfe"                                  # bytes that are not UTF-8 at all
CUT = "写到一半".encode("utf-8")[:-1]               # a Chinese character, one byte short
SEPS = {"U+2028": chr(0x2028), "U+2029": chr(0x2029), "U+0085": chr(0x0085)}


def put(f: Path, data: bytes) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def jl(rec: dict, nl: bytes = b"\n") -> bytes:
    """One record the way the writers write it where they use ensure_ascii=False."""
    return json.dumps(rec, ensure_ascii=False).encode("utf-8") + nl


def jl_ascii(rec: dict) -> bytes:
    return json.dumps(rec).encode("utf-8") + b"\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = Paths(self.root)


class TestLedger(Base):
    def row(self, rid, **kw):
        return {"run_id": rid, "ts": 1, "label": "x", **kw}

    def test_a_bad_byte_costs_only_its_line(self):
        bad = b'{"run_id": "r2", "ts": 1, "label": "a' + RAW + b'b"}\n'
        put(self.p.ledger, jl(self.row("r1")) + bad + jl(self.row("r3")) + b'{"run_id": "r4", "label": "' + CUT)
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["r1", "r3"])

    def test_separators_inside_a_record(self):
        for name, ch in SEPS.items():
            with self.subTest(name):
                put(self.p.ledger, jl(self.row("r1")) + jl(self.row("r2", task=f"a{ch}b")) + jl(self.row("r3")))
                got = ledger.rows(self.p)
                self.assertEqual([r["run_id"] for r in got], ["r1", "r2", "r3"])
                self.assertEqual(got[1]["task"], f"a{ch}b")

    def _run(self, rid, ts, inp, sid="s1"):
        d = self.p.runs / rid
        d.mkdir(parents=True)
        rec = {"run_id": rid, "ts": ts, "to": "codex", "label": "x", "attempts": [{
            "agent": "codex", "session_id": sid, "model": "gpt-6-luna", "rung": "codex:gpt-6-luna", "seconds": 1.0,
            "usage": {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": 10}, "ae_usd": 1.0}]}
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        return jl_ascii({"run_id": rid, "ts": ts})

    def test_repair_gives_the_other_lines_back_byte_for_byte(self):
        r1, r2 = self._run("r1", 1, 100), self._run("r2", 2, 300)
        bad = b'{"run_id": "rx", "label": "a' + RAW + b'b"}\n'
        cut = b'{"run_id": "ry", "label": "' + CUT                  # no newline: the last line is cut off
        sep = jl({"type": "verify", "run_id": "r1", "note": "a" + SEPS["U+2028"] + "b" + SEPS["U+0085"] + "c"})
        put(self.p.ledger, r1 + bad + sep + r2 + cut)
        out = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(out["runs_fixed"], 1)
        data = self.p.ledger.read_bytes().replace(b"\r\n", b"\n")
        lines = data.split(b"\n")
        self.assertEqual(lines[0], r1.rstrip(b"\n"))                # untouched rows stay as written
        self.assertEqual(lines[1] + b"\n", bad)                     # the damaged line: the bytes it was
        self.assertEqual(lines[2] + b"\n", sep)                     # the record with separators: whole, one line
        self.assertIn(b'"ae_usd"', lines[3])                        # the row that was repaired
        self.assertEqual(lines[4], cut)
        self.assertEqual(len(lines), 6)                             # five lines and the final newline
        baks = list(self.p.ledger.parent.glob("ledger.jsonl.bak-*"))
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_bytes().replace(b"\r\n", b"\n"), r1 + bad + sep + r2 + cut + b"\n")


class TestQuota(Base):
    def test_claude_readings_with_a_bad_byte(self):
        now = time.time()
        good = lambda w: jl_ascii({"ts": now, "agent": "claude", "window": w, "used": 0.5})
        put(quota._file(self.p), good("a") + b'{"ts": 1, "window": "x' + RAW + b'"}\n' + good("b") + CUT)
        self.assertEqual([r["window"] for r in quota.claude_readings(self.p)], ["a", "b"])

    def test_recent_stops_with_a_bad_byte_and_separators(self):
        f = quota._stops_file(self.p)
        put(f, jl({"run_id": "r1", "model": "m"}) + b'{"run_id": "r2", "model": "a' + RAW + b'"}\n'
            + jl({"run_id": "r3", "model": "a" + SEPS["U+2028"] + "b"}) + jl({"run_id": "r4", "model": "x"}))
        got = quota.recent_stops(self.p, n=10)
        self.assertEqual([r["run_id"] for r in got], ["r1", "r3", "r4"])
        self.assertEqual(got[1]["model"], "a" + SEPS["U+2028"] + "b")

    def test_recent_stops_keeps_the_last_n_lines(self):
        put(quota._stops_file(self.p), b"".join(jl({"run_id": f"r{i}"}) for i in range(1, 6)))
        self.assertEqual([r["run_id"] for r in quota.recent_stops(self.p, n=2)], ["r4", "r5"])


class TestHookTimeout(Base):
    def rec(self, step="x"):
        return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cmd": "mem", "step": step,
                "elapsed_s": 1.0, "limit_s": 1}

    def test_recent_with_a_bad_byte_and_separators(self):
        put(hooktimeout.log_file(self.p), jl(self.rec("one")) + b'{"at": "2099-01-01T00:00:00+00:00", "step": "a'
            + RAW + b'"}\n' + jl(self.rec("a" + SEPS["U+2029"] + "b")) + jl(self.rec("last")))
        self.assertEqual([r["step"] for r in hooktimeout.recent(self.p)], ["one", "a" + SEPS["U+2029"] + "b", "last"])

    def test_a_cut_last_line(self):
        put(hooktimeout.log_file(self.p), jl(self.rec("one")) + b'{"at": "' + CUT)
        self.assertEqual([r["step"] for r in hooktimeout.recent(self.p)], ["one"])


class TestLeadCost(Base):
    def test_a_transcript_line_with_separators_reads_whole(self):
        # the lead's own transcripts are written by other tools that leave U+2028 etc. as they are
        f = self.root / "t.jsonl"
        put(f, jl({"n": 1}) + jl({"n": 2, "text": "a" + SEPS["U+2028"] + "b" + SEPS["U+0085"]}) + jl({"n": 3}))
        self.assertEqual([r["n"] for r in leadcost._lines(f)], [1, 2, 3])


class TestDailyQuotaNotes(Base):
    def test_a_hand_written_note_with_a_separator_reads_whole(self):
        put(daily_quota.notes_path(self.p), jl({"kind": "wait", "id": "r1", "ts": 1, "note": "a" + SEPS["U+2028"] + "b"})
            + jl({"kind": "done", "id": "p1", "ts": 2}))
        notes, bad = daily_quota.load_notes(self.p)
        self.assertEqual((len(notes), bad), (2, 0))
        self.assertEqual(notes[0]["note"], "a" + SEPS["U+2028"] + "b")


class TestImproveList(Env):
    """The real command in the repo's isolated test environment."""

    def test_list_skips_damaged_lines_and_prints_no_content_of_them(self):
        f = paths().state / "improvements.jsonl"
        row = lambda t, **kw: {"ts": "2026-01-01T00:00:00", "by": "user", "target": t, "problem": "p", "fix": "",
                               "status": "open", **kw}
        put(f, jl(row("first")) + b'{"target": "SECRETBAD' + RAW + b'"}\n' + b"not json at all\n"
            + jl(row("second", problem="a" + SEPS["U+2028"] + "b")) + b"\n" + b'{"target": "SECRETCUT' + CUT)
        r = self.ccx("improve", "list")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        got = json.loads(r.stdout)
        self.assertEqual([x["target"] for x in got], ["first", "second"])
        self.assertEqual(got[1]["problem"], "a" + SEPS["U+2028"] + "b")
        self.assertNotIn("SECRET", r.stdout + r.stderr)
        self.assertIn("3 damaged improvements were skipped", r.stderr)      # a count and type names, nothing else

    def test_no_note_on_stderr_when_nothing_was_skipped(self):
        put(paths().state / "improvements.jsonl", jl({"target": "a", "status": "open"}))
        r = self.ccx("improve", "list")
        self.assertEqual(r.stderr, "")

    def test_an_all_valid_file_lists_as_before(self):
        f = paths().state / "improvements.jsonl"
        put(f, jl({"target": "a", "status": "open"}) + jl({"target": "b", "status": "done"}))
        self.assertEqual([x["target"] for x in json.loads(self.ccx("improve", "list").stdout)], ["a"])
        self.assertEqual([x["target"] for x in json.loads(self.ccx("improve", "list", "--all").stdout)], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
