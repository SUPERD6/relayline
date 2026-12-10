"""#904: Codex compresses old session files (rollout-*.jsonl.zst). ccx does not decode them, but says how many it
passed over; without any, every output is what it was."""
import json
import os
import time
import unittest

from test_report import ReportEnv
from test_transcript import _w, codex_events

from ccx import transcript, usage

UUID = "019a0000-0000-7000-8000-0000000000{:02d}"
FIELD = "codex_compressed_unread"


class CompressedEnv(ReportEnv):
    def day(self):
        d = self.home_codex / "sessions" / "2026" / "10" / "22"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def zst(self, n, age_days=0.0):
        f = self.day() / f"rollout-2026-10-22T00-00-00-{UUID.format(n)}.jsonl.zst"
        f.write_bytes(b"")                     # only the name and time are used
        t = time.time() - age_days * 86400
        os.utime(f, (t, t))
        return f


class TestUsage(CompressedEnv):
    def test_counted_in_the_window_without_ccx_sub_runs(self):
        self.zst(1)
        self.zst(2, age_days=40)               # older than the window
        self.zst(3)                            # a ccx sub-run: already in the ledger
        self.codex_rollout(UUID.format(4))
        (self.day() / f"rollout-{UUID.format(4)}.jsonl.zst").write_bytes(b"")   # its plain file is read
        unread = []
        events, _ = usage.codex_events(time.time() - 30 * 86400, {UUID.format(3)}, home=self.home_codex,
                                       unread=unread)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(unread), 1)
        self.assertIn(UUID.format(1), unread[0])

    def test_send_list_says_it(self):
        self.codex_rollout("x1")
        self.assertNotIn(FIELD, self.j("send", "--to", "codex", "--list"))
        self.zst(1)
        self.zst(2, age_days=3)                # outside the list's 48 hours
        self.assertEqual(self.j("send", "--to", "codex", "--list")[FIELD], 1)

    def test_since_mtime_bounds_the_count(self):
        self.zst(1, age_days=3)
        unread = []
        self.assertIsNone(transcript.find_session("codex", self.work, set(), codex_home=self.home_codex,
                                                  since_mtime=time.time() - 86400, unread=unread))
        self.assertEqual(unread, [])

    def test_stats_report_lead_and_threads(self):
        self.codex_rollout("x1")
        before = {"stats": self.j("stats", "--summary"), "report": self.j("report"), "lead": self.j("lead")}
        for out in before.values():
            self.assertNotIn(FIELD, out)
        page = self.hub / "ccx" / "report" / "index.html"
        self.assertNotIn("compressed Codex", page.read_text(encoding="utf-8"))
        self.assertNotIn(FIELD, (page.parent / "summary.json").read_text(encoding="utf-8"))
        self.zst(1)
        self.zst(2)
        stats = self.j("stats", "--summary")
        self.assertEqual(stats[FIELD], 2)
        self.assertEqual(stats["totals"], before["stats"]["totals"])          # no number changes
        report = self.j("report")
        self.assertEqual(report[FIELD], 2)
        self.assertIn("2 compressed Codex session file(s)", page.read_text(encoding="utf-8"))
        self.assertEqual(json.loads((page.parent / "summary.json").read_text(encoding="utf-8"))[FIELD], 2)
        self.assertEqual(self.j("lead")[FIELD], 2)
        unread = []
        usage.codex_threads(home=self.home_codex, unread=unread)
        self.assertEqual(len(unread), 2)


class TestHandoff(CompressedEnv):
    def handoff(self, *more, code=0):
        r = self.ccx("handoff", "--from-transcript", "codex", "--to", "claude", "--no-model", *more)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def note(self):
        return (self.work / ".ccx" / "handoff.md").read_text(encoding="utf-8")

    def test_says_when_a_newer_session_is_compressed(self):
        main = _w(self.day() / "rollout-0-main.jsonl", codex_events(str(self.work.resolve())))
        self.zst(1, age_days=3)                # older than the one read: cannot be the latest
        out = json.loads(self.handoff().stdout)
        self.assertNotIn(FIELD, out)
        self.assertNotIn("compressed Codex", self.note())
        t = time.time() - 86400
        os.utime(main, (t, t))
        self.zst(2)
        out = json.loads(self.handoff().stdout)
        self.assertEqual(out[FIELD], 1)
        self.assertIn("1 compressed Codex session file(s)", self.note())

    def test_session_that_is_only_compressed(self):
        self.zst(1)
        self.zst(2)
        r = self.handoff("--session", UUID.format(1), code=3)
        self.assertIn("1 compressed Codex session file(s)", r.stdout + r.stderr)

    def test_fresh_says_it(self):
        main = _w(self.day() / "rollout-0-main.jsonl", codex_events(str(self.work.resolve())))
        t = time.time() - 86400
        os.utime(main, (t, t))
        self.zst(1)
        out = self.j("fresh", "--as", "codex", "--no-model")
        self.assertEqual(out[FIELD], 1)
        self.assertIn("1 compressed Codex session file(s)", self.note())

    def test_says_it_when_nothing_is_found(self):
        r = self.handoff(code=3)
        self.assertNotIn("compressed", r.stdout + r.stderr)
        self.zst(1)
        r = self.handoff(code=3)
        self.assertIn("1 compressed Codex session file(s)", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
