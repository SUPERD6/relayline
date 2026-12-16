"""#813: `recover.close_dead` counts only the attempt that was killed. A resumed Claude session keeps one transcript
file under one session id, so the earlier attempts' requests were summed in too (and a Haiku request over 100k tokens
is now priced 5x, #794). `reqstats.attempt_lines` keeps the transcript rows stamped at or after the attempt's start.
Hand-built transcripts only; no real CLI is run.

Hand calculation (Haiku 5.5, $ per MTok: input 0.10, 1h cache write 0.20, read 0.01, output 0.50):
  old request (a day before): 1,000 fresh + 1,000 write(1h) + 149,000 read + 2,000 out, prompt 151,000 > 100,000
      flat 2,790 -> long x5 = 13,950 -> $0.01395
  this attempt: 1,000 fresh + 9,000 read + 500 out, prompt 10,000, flat 100 + 90 + 250 = 440 -> $0.00044
  both counted (the bug): the old request is priced long too, the total is far above $0.00044
  (a reviewer measured $0.013966 on the first fixture of this kind).
"""
import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import ledger, recover, reqstats  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_long_prompt_paths_794 import HAIKU, _slug, iso, msg  # noqa: E402

T0 = 1_800_000_000.0           # a whole second: its ISO text parses back to exactly this float
SID = "sess-813"


def line(mid, ts, out=500):
    return json.dumps(msg(mid, HAIKU, 1000, 0, 9000, out, SID, ts))


class TestAttemptLines(Env):
    """`reqstats.attempt_lines` itself: time stamps, the fallback, never an exception."""

    def put(self, rows, sid=SID):
        proj = self.home_claude / "projects" / _slug(self.work)
        proj.mkdir(parents=True, exist_ok=True)
        (proj / f"{sid}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")

    def read(self, stdout="", since=T0, sid=SID, cwd=None):
        with mock.patch.dict(os.environ, self.env):
            return reqstats.attempt_lines(stdout, sid, self.work if cwd is None else cwd, since)

    def ids(self, lines):
        return [json.loads(x)["message"]["id"] for x in lines]

    def test_window_keeps_rows_at_or_after_since(self):
        self.put([line("old", T0 - 86400), line("edge-before", T0 - 0.001), line("edge", T0), line("new", T0 + 5)])
        self.assertEqual(self.ids(self.read()), ["edge", "new"])        # equal to `since` is kept, a ms earlier is not

    def test_z_offset_and_naive_timestamps(self):
        t = datetime.fromtimestamp(T0, timezone.utc)
        plus8 = t.astimezone(timezone(timedelta(hours=8)))
        rows = []
        for mid, stamp in (("z-old", iso(T0 - 1)), ("z", iso(T0)),
                           ("plus8", plus8.isoformat()), ("plus8-old", (plus8 - timedelta(seconds=1)).isoformat()),
                           ("minus5", t.astimezone(timezone(timedelta(hours=-5))).isoformat())):
            e = json.loads(line(mid, T0))
            e["timestamp"] = stamp
            rows.append(json.dumps(e))
        naive = json.loads(line("naive", T0))              # no offset: this machine's local time, like usage._ts
        naive["timestamp"] = datetime.fromtimestamp(T0 + 1).replace(microsecond=0).isoformat()
        rows.append(json.dumps(naive))
        self.put(rows)
        self.assertEqual(self.ids(self.read()), ["z", "plus8", "minus5", "naive"])

    def test_rows_without_a_usable_timestamp_are_kept(self):
        rows = []
        for mid, stamp in (("missing", None), ("junk", "yesterday-ish"), ("number", 123), ("empty", ""),
                           ("old", iso(T0 - 100))):
            e = json.loads(line(mid, T0))
            if stamp is None:
                e.pop("timestamp")
            else:
                e["timestamp"] = stamp
            rows.append(json.dumps(e))
        self.put(rows)
        self.assertEqual(self.ids(self.read()), ["missing", "junk", "number", "empty"])    # only a proven-old row goes

    def test_since_zero_keeps_every_row_and_other_lines_are_dropped(self):
        self.put([line("old", T0 - 86400), "not json at all {", json.dumps({"type": "user", "usage": 1}),
                  json.dumps({"type": "cost-state", "sessionId": ""}), line("new", T0 + 1)])
        self.assertEqual(self.ids(self.read(since=0.0)), ["old", "new"])

    def test_a_half_written_last_row_is_skipped_and_the_rest_counted(self):
        whole = line("new", T0 + 5)
        half = line("cut", T0 + 6)[:-25]          # the process died mid-write: still has "assistant" and "usage"
        self.assertIn('"usage"', half)
        self.put([line("old", T0 - 10), whole, half])
        out = line("from-stream", T0 + 7)
        self.assertEqual(self.ids(self.read(stdout=out)), ["new"])      # not the stream, not the old row

    def test_no_transcript_means_stdout_lines(self):
        out = line("from-stream", T0) + "\n" + line("two", T0)
        self.assertEqual(self.read(stdout=out), out.splitlines())                     # file missing
        self.assertEqual(self.read(stdout=out, sid=None), out.splitlines())           # no session id
        self.assertEqual(self.read(stdout=out, cwd=Path(self.tmp.name) / "nowhere"), out.splitlines())
        self.assertEqual(self.read(), [])                                             # nothing at all

    def test_nothing_in_the_window_means_stdout_lines(self):
        self.put([line("old", T0 - 86400)])
        out = line("from-stream", T0 + 3)
        self.assertEqual(self.read(stdout=out), [out])

    def test_unreadable_transcript_never_raises(self):
        proj = self.home_claude / "projects" / _slug(self.work)
        (proj / f"{SID}.jsonl").mkdir(parents=True)                  # opening it as a file fails (OSError)
        self.assertEqual(self.read(stdout="x"), ["x"])
        with mock.patch.dict(os.environ, self.env), mock.patch("ccx.transcript.claude_project_dirs",
                                                                  side_effect=RuntimeError("odd")):
            self.assertEqual(reqstats.attempt_lines("y", SID, self.work, T0), ["y"])


class TestCloseDeadWindow(Env):
    def close(self, rows, cli="claude", agent="claude", model="haiku", sid=SID, t0=T0, put=True):
        p = Paths(self.hub)
        run_id = time.strftime("%Y%m%d-%H%M%S-") + f"w813-{sid}-{cli}"
        d = p.runs / run_id
        d.mkdir(parents=True)
        if put:
            proj = self.home_claude / "projects" / _slug(self.work)
            proj.mkdir(parents=True, exist_ok=True)
            (proj / f"{sid}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")
        ledger.write_record(d, {"run_id": run_id, "to": agent, "state": "running", "attempts": [], "ts": t0,
                                "cwd": str(self.work), "session_id": sid,
                                "current": {"n": 0, "agent": agent, "cli": cli, "model": model, "tier": "x",
                                            "rung": f"{agent}:{model}:low", "effort": "low", "t0": t0}})
        with mock.patch.dict(os.environ, self.env):
            rec = recover.close_dead(p, run_id, "interrupted", "interrupted", "gone", "test", attempt_kind="killed")
        return rec["attempts"][0]

    def old_long(self, ts):
        return json.dumps(msg("old", HAIKU, 1000, 1000, 149000, 2000, SID, ts))

    def test_a_resumed_session_counts_only_this_attempt(self):
        a = self.close([self.old_long(T0 - 86400), line("new", T0 + 5)])
        self.assertEqual((a["usage"]["input_tokens"], a["usage"]["cached_input_tokens"], a["usage"]["output_tokens"]),
                         (1000, 9000, 500))
        self.assertAlmostEqual(a["ae_usd"], 0.00044, places=6)        # was 0.013966 with the old request counted
        self.assertTrue(a["recovered"])

    def test_the_boundary_second_belongs_to_this_attempt(self):
        a = self.close([line("before", T0 - 0.001), line("edge", T0)])
        self.assertEqual(a["usage"]["output_tokens"], 500)             # `edge` only (== since), not `before`
        b = self.close([line("a", T0), line("b", T0 + 1)], sid="sess-813b")
        self.assertEqual(b["usage"]["output_tokens"], 1000)

    def test_only_old_rows_means_no_usage_not_the_old_usage(self):
        a = self.close([self.old_long(T0 - 86400)])
        self.assertEqual((a["usage"], a["ae_usd"]), ({}, None))

    def test_a_sidechain_row_in_the_window_still_counts_in_usage_only(self):
        side = json.loads(line("side", T0 + 2, out=700))
        side["isSidechain"] = True
        a = self.close([line("main", T0 + 1), json.dumps(side)])
        self.assertEqual(a["usage"]["output_tokens"], 1200)            # modelUsage-like total includes helpers
        self.assertAlmostEqual(a["ae_usd"], (100 + 90 + 250 + 100 + 90 + 350) / 1e6, places=6)

    def test_no_transcript_is_the_same_as_before(self):
        a = self.close(None, put=False)
        self.assertEqual((a["usage"], a["ae_usd"]), ({}, None))

    def test_codex_and_other_agents_do_not_read_the_claude_transcript(self):
        rows = [line("new", T0 + 5)]
        c = self.close(rows, cli="codex", agent="codex", model="gpt-6-luna", sid="sess-813c")
        self.assertEqual((c["usage"], c["ae_usd"]), ({}, None))
        proj = self.home_claude / "projects" / _slug(self.work)
        self.assertTrue((proj / "sess-813c.jsonl").exists())            # it is there, and was not read

    def test_the_transcript_not_the_stream_is_read_818(self):
        """#818: the stream's output_tokens are placeholders; only the transcript's window counts, and with nothing
        in it (or no transcript at all) the usage is unknown, never the stream's."""
        proj = self.home_claude / "projects" / _slug(self.work)
        proj.mkdir(parents=True)
        (proj / f"{SID}.jsonl").write_text(self.old_long(T0 - 5) + "\n" + line("t", T0 + 2) + "\n", encoding="utf-8",
                                           newline="")
        with mock.patch.dict(os.environ, self.env):
            u, _ = recover.partial_usage("claude", SID, stdout=line("s", T0 + 1) + "\n", cwd=self.work, since=T0)
            u2, _ = recover.partial_usage("claude", SID, stdout=line("s", T0 + 1) + "\n", cwd=self.work,
                                          since=T0 + 3)                                   # window empty: unknown
            u3, _ = recover.partial_usage("claude", SID, cwd=self.work)                   # no `since`: whole file
            u4, _ = recover.partial_usage("claude", "no-such-session", stdout=line("s", T0 + 1) + "\n",
                                          cwd=self.work, since=T0)                        # no transcript: unknown
        self.assertEqual(u["output_tokens"], 500)                     # the transcript's row, not the stream's
        self.assertEqual((u2, u4), ({}, {}))
        self.assertEqual(u3["output_tokens"], 2500)

if __name__ == "__main__":
    unittest.main()
