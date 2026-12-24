"""#1679: when `ledger.lock` cannot be had, the row goes to a side file (never appended without the lock); every reader
counts it once, the next writer that gets the lock merges it in, and a lock file that never opens is said, not hidden."""
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ccx import jsonfile, ledger, ledger_repair, viewreader, waitcount
from ccx.config import Paths
from ccx.logfile import open_append
from test_ccx import Env

NOW = time.time()
RUN = {"run_id": "r1", "attempts": [], "to": "codex", "start_tier": "low", "ts": NOW}
EVENT = {"type": "verify", "run_id": "r1", "ok": True}
OLD = (json.dumps(ledger._slim({**RUN, "run_id": "old"}), ensure_ascii=False) + "\n").encode()


class SideEnv(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.p.ledger.write_bytes(OLD)

    def side_files(self):
        d = ledger.side_dir(self.p)
        return sorted(d.glob("*.jsonl")) if d.exists() else []

    def write_busy(self, write, record):
        with patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", new_callable=io.StringIO) as err:
            lock.return_value.__enter__.side_effect = TimeoutError
            write(self.p, record)
        return err.getvalue()

    def ids(self):
        return [r.get("run_id") for r in ledger.rows(self.p)]


class TestWrite(SideEnv):
    def test_busy_lock_writes_a_side_file_not_the_ledger(self):
        err = self.write_busy(ledger.append_event, EVENT)
        self.assertEqual(self.p.ledger.read_bytes(), OLD)       # not touched without the lock
        [f] = self.side_files()
        row = json.loads(f.read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in row.items() if k not in ("side_id", "side_after", "side_anchor")}, EVENT)
        self.assertEqual(row["side_id"], f.stem)
        self.assertEqual(row["side_after"], 1)                      # the ledger had one line when it was written
        self.assertEqual(row["side_anchor"], ledger._line_key(OLD.decode().rstrip("\n")))      # and this was it
        self.assertIn("ccx: ledger lock was busy, row kept in", err)
        self.assertNotIn("without it", err)

    def test_many_writers_at_once_each_get_their_own_file(self):
        with patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", new_callable=io.StringIO):
            lock.return_value.__enter__.side_effect = TimeoutError
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda i: ledger.append_event(self.p, {"type": "verify", "run_id": f"e{i}"}), range(40)))
        self.assertEqual(len(self.side_files()), 40)
        self.assertEqual(sorted(self.ids()), sorted(["old"] + [f"e{i}" for i in range(40)]))
        self.assertEqual(ledger.unreadable_lines(self.p), 0)

    def test_append_marks_booked_after_a_side_write(self):
        (self.p.runs / "r1").mkdir(parents=True)
        self.write_busy(ledger.append, RUN)
        self.assertTrue((self.p.runs / "r1" / "final.row").exists())    # booked: the row is read from the side file
        self.assertIn("r1", self.ids())

    def test_side_file_cannot_be_written_either_raises(self):
        with patch.object(ledger, "_write_side", side_effect=PermissionError("denied")), \
                patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", new_callable=io.StringIO):
            lock.return_value.__enter__.side_effect = TimeoutError
            with self.assertRaises(OSError) as e:
                ledger.append_event(self.p, EVENT)
        self.assertIn("not recorded", str(e.exception))
        self.assertEqual(self.p.ledger.read_bytes(), OLD)


class TestRead(SideEnv):
    def test_rows_stats_and_report_count_a_side_row_once(self):
        self.write_busy(ledger.append, RUN)
        self.assertEqual(self.ids(), ["old", "r1"])
        self.assertEqual(sum(s["runs"] for s in ledger.stats(self.p)), 2)
        from ccx import report
        self.assertEqual([r["run_id"] for r in report.collect(self.p, include_lead=False)["runs"]], ["old", "r1"])

    def test_append_once_sees_a_side_row_and_does_not_write_it_again(self):
        self.write_busy(ledger.append, RUN)
        with patch.object(ledger, "_merge_side", side_effect=OSError("cannot merge now")):
            self.assertFalse(ledger.append_once(self.p, RUN))
        self.assertEqual(self.ids(), ["old", "r1"])
        self.assertEqual(len(self.side_files()), 1)                     # still there, still read

    def test_a_merged_row_left_in_its_side_file_is_counted_once(self):
        self.write_busy(ledger.append, RUN)
        real = Path.unlink

        def stuck(self_, *a, **k):            # Windows: a reader has the side file open, it cannot be deleted
            if self_.parent.name == ledger.SIDE_DIR:
                raise PermissionError("in use")
            return real(self_, *a, **k)

        with patch.object(Path, "unlink", stuck):
            ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
        self.assertEqual(len(self.side_files()), 1)
        self.assertEqual(self.ids(), ["old", "r1", "n1"])
        self.assertEqual(sum(s["runs"] for s in ledger.stats(self.p)), 2)
        ledger.append_event(self.p, {"type": "note", "run_id": "n2"})     # the next merge deletes it, adds nothing
        self.assertEqual(self.side_files(), [])
        self.assertEqual(self.ids(), ["old", "r1", "n1", "n2"])

    def test_ui_reader_sees_side_rows_once_and_keeps_its_own_state(self):
        rd = viewreader.Reader(self.p)
        self.assertEqual([r["run_id"] for r in rd.ledger_rows()], ["old"])
        self.write_busy(ledger.append_event, EVENT)
        self.assertEqual([r["run_id"] for r in rd.ledger_rows()], ["old", "r1"])
        self.assertIn("r1", ledger.last_verdicts(rd.ledger_rows()))
        self.assertEqual([r["run_id"] for r in rd.records(self.p.ledger, ledger.read_row)], ["old"])  # not mutated
        real = Path.unlink
        with patch.object(Path, "unlink", lambda s, *a, **k: (_ for _ in ()).throw(PermissionError("in use"))
                          if s.parent.name == ledger.SIDE_DIR else real(s, *a, **k)):
            ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
        self.assertEqual([r["run_id"] for r in rd.ledger_rows()], ["old", "r1", "n1"])

    def test_waiting_count_cache_changes_with_a_side_file(self):
        before = waitcount.book(self.p)
        self.write_busy(ledger.append_event, EVENT)
        self.assertNotEqual(waitcount.book(self.p), before)


class TestMerge(SideEnv):
    def test_next_locked_write_merges_side_rows_first_and_deletes_them(self):
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "a"})
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "b"})
        ledger.append_event(self.p, {"type": "verify", "run_id": "c"})
        self.assertEqual(self.side_files(), [])
        lines = self.p.ledger.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["run_id"] for x in lines], ["old", "a", "b", "c"])
        self.assertEqual(self.ids(), ["old", "a", "b", "c"])

    def test_append_once_merges(self):
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "a"})
        self.assertTrue(ledger.append_once(self.p, {**RUN, "run_id": "r2"}))
        self.assertEqual(self.side_files(), [])
        self.assertEqual(self.ids(), ["old", "a", "r2"])

    def test_repair_rewrite_keeps_side_id(self):
        sid = "00000000000000000001-1-abcd"
        self.p.ledger.write_text(json.dumps({"run_id": "r1", "side_id": sid}) + "\n", encoding="utf-8")
        out = {"unreadable_lines": 0}
        ledger._rewrite_ledger(self.p, {"r1": json.dumps({"run_id": "r1", "fixed": True})}, out)
        [row] = [json.loads(x) for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(row, {"run_id": "r1", "fixed": True, "side_id": sid})


class TestLockNeverOpens(SideEnv):
    def test_lock_path_is_a_folder(self):
        (self.p.state / "ledger.lock").mkdir()
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            ledger.append_event(self.p, EVENT)
        self.assertEqual(self.p.ledger.read_bytes(), OLD)
        self.assertEqual(len(self.side_files()), 1)
        self.assertIn("could not be opened", err.getvalue())
        self.assertIn("is a folder: remove it", err.getvalue())
        self.assertEqual(self.ids(), ["old", "r1"])
        (self.p.state / "ledger.lock").rmdir()                         # fixed: the next write merges
        ledger.append_event(self.p, {"type": "verify", "run_id": "r2"})
        self.assertEqual(self.side_files(), [])
        self.assertEqual(self.ids(), ["old", "r1", "r2"])

    def test_lock_file_denied(self):
        with patch("ccx.oslock.wait_lock", side_effect=PermissionError("denied")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            ledger.append_event(self.p, EVENT)
        self.assertEqual(len(self.side_files()), 1)
        self.assertIn("PermissionError: denied", err.getvalue())
        self.assertIn("check that this user can create and write", err.getvalue())


class TestOrder(SideEnv):
    """A side row stands where it was written: a row the lock's holder wrote to the ledger after it comes after it,
    before the merge and after it, for every reader that takes the last row (or the order) as the answer."""

    def holder_writes(self, row):
        """What the process holding ledger.lock appends meanwhile (it took the lock before the side file existed)."""
        with open_append(self.p.ledger) as f:
            f.write(json.dumps(row) + "\n")

    def test_a_later_ledger_row_stays_later(self):
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "r1", "ok": False, "ts": NOW})  # first
        self.write_busy(ledger.append_event, {"type": "dismiss", "run_id": "old", "ts": NOW})
        self.holder_writes({"type": "verify", "run_id": "r1", "ok": True, "ts": NOW})                  # then this
        self.holder_writes({"type": "verify", "run_id": "old", "ok": True, "ts": NOW})  # undoes the dismissal before it
        # rows: old, [side: verify r1 False, dismiss old], verify r1 True, verify old True
        rows = ledger.rows(self.p)
        self.assertEqual([r.get("type") for r in rows], [None, "verify", "dismiss", "verify", "verify"])
        self.assertEqual({r["run_id"]: r["ok"] for r in rows if r.get("type") == "verify"}["r1"], True)
        self.assertFalse(rows[0].get("dismissed"))
        self.assertEqual(ledger.last_verdicts(viewreader.Reader(self.p).ledger_rows())["r1"]["ok"], True)
        ledger.append_event(self.p, {"type": "note", "run_id": "n1"})                              # merges
        self.assertEqual(self.side_files(), [])
        lines = [json.loads(x) for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(r.get("type"), r.get("ok")) for r in lines],
                         [(None, None), ("verify", False), ("dismiss", None), ("verify", True), ("verify", True),
                          ("note", None)])
        self.assertTrue(all("side_after" not in r and "side_anchor" not in r for r in lines))
        rows = ledger.rows(self.p)
        self.assertEqual({r["run_id"]: r["ok"] for r in rows if r.get("type") == "verify"}["r1"], True)
        self.assertFalse(rows[0].get("dismissed"))
        from ccx import report
        self.assertEqual(report.collect(self.p, include_lead=False)["verdicts"]["r1"], True)
        self.assertEqual(ledger.last_verdicts(viewreader.Reader(self.p).ledger_rows())["r1"]["ok"], True)
        self.assertTrue(list(self.p.state.glob("ledger.jsonl.bak-merge")))

    def test_nothing_written_meanwhile_is_a_plain_append(self):
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "a"})
        ino = self.p.ledger.stat().st_ino
        ledger.append_event(self.p, {"type": "verify", "run_id": "b"})
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["old", "a", "b"])
        self.assertEqual(self.p.ledger.stat().st_ino, ino)                 # not rewritten
        self.assertFalse(list(self.p.state.glob("ledger.jsonl.bak-merge")))


class TestDoctor(SideEnv):
    def test_doctor_says_how_many_side_rows_wait(self):
        from test_ccx import FAKES
        env = {f"CCX_{a.upper()}_BIN": str(FAKES / f"fake_{a}.py") for a in ("claude", "codex", "gemini", "dsh")}
        env["CCX_ZSTD_DECODER"] = "none"
        clean = self.ccx("doctor", env=env)
        self.assertNotIn("ledger side files", clean.stdout)
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "a"})
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "b"})
        out = self.ccx("doctor", env=env)
        self.assertRegex(out.stdout, r"(?m)^ledger side files\s+WARN\s+2 row\(s\) in .* the next ledger write merges them")
        self.assertEqual(out.returncode, clean.returncode, out.stderr)


class TestVerdictsAtStart(SideEnv):
    def test_the_quick_look_at_the_verdicts_sees_a_side_row_in_its_place(self):
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "r1", "ok": False})
        self.assertEqual(ledger.read_verdicts(self.p)["r1"]["ok"], False)
        with open_append(self.p.ledger) as f:                       # the lock's holder, later
            f.write(json.dumps({"type": "verify", "run_id": "r1", "ok": True}) + "\n")
        self.assertEqual(ledger.read_verdicts(self.p)["r1"]["ok"], True)


class TestRaces(SideEnv):
    """Review of #1679: the count of ledger lines a side row is placed by is taken without the lock."""

    def holder_writes(self, row):
        with open_append(self.p.ledger) as f:
            f.write(json.dumps(row) + "\n")

    def side_write_with_merge_between(self, row):
        """Write `row` to a side file while another process merges the side files after this one counted the
        ledger's lines and before its file is written (the call to secrets.token_hex sits between the two)."""
        import secrets
        real, done = secrets.token_hex, []

        def merge_now(n):
            if not done:
                done.append(1)
                ledger._merge_side(self.p)
            return real(n)

        with patch("ccx.ledger.secrets.token_hex", side_effect=merge_now):
            self.write_busy(ledger.append_event, row)
        self.assertTrue(done)

    def order(self):
        return [r.get("run_id") for r in ledger.rows(self.p)]

    def test_a_rewriting_merge_between_count_and_write(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})       # kept aside, ledger: [old]
        self.holder_writes({"type": "note", "run_id": "h"})                           # then the holder writes h
        self.side_write_with_merge_between({"type": "note", "run_id": "s2"})          # counted [old, h]; merge: s1 in
        self.assertEqual(self.order(), ["old", "s1", "h", "s2"])
        ledger.append_event(self.p, {"type": "note", "run_id": "n"})
        lines = [json.loads(x)["run_id"] for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines, ["old", "s1", "h", "s2", "n"])

    def test_an_appending_merge_between_count_and_write(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})       # kept aside, ledger: [old]
        self.side_write_with_merge_between({"type": "note", "run_id": "s2"})          # counted [old]; merge: s1 last
        self.assertEqual(self.order(), ["old", "s1", "s2"])
        ledger.append_event(self.p, {"type": "note", "run_id": "n"})
        lines = [json.loads(x)["run_id"] for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines, ["old", "s1", "s2", "n"])

    def test_a_row_an_older_ccx_appends_during_a_rewriting_merge_is_kept(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        self.holder_writes({"type": "note", "run_id": "h"})
        real = ledger.write_log_text

        def write(path, text):
            real(path, text)
            if path.name == "ledger.jsonl.bak-merge":          # after the merge read the ledger, before it replaces it
                self.holder_writes({"type": "note", "run_id": "legacy"})       # an older ccx appends without the lock

        with patch("ccx.ledger.write_log_text", write):
            ledger.append_event(self.p, {"type": "note", "run_id": "n"})
        self.assertEqual(self.order(), ["old", "s1", "h", "legacy", "n"])

    def test_stale_tmp_files_are_cleared_by_a_merge(self):
        import os
        d = ledger.side_dir(self.p)
        d.mkdir(parents=True)
        old, new = d / "1-1-1-a.tmp", d / "2-2-2-b.tmp"
        old.write_text("x", encoding="utf-8")
        new.write_text("y", encoding="utf-8")
        os.utime(old, (NOW - 7200, NOW - 7200))
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        ledger.append_event(self.p, {"type": "note", "run_id": "n"})
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())                          # a writer may still be about to rename it

    def test_side_file_is_put_in_place_with_retries(self):
        with patch.object(jsonfile, "replace", wraps=jsonfile.replace) as rep:
            self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        self.assertTrue(any(c.args[1].parent.name == ledger.SIDE_DIR for c in rep.call_args_list))


class TestADamagedSideFile(SideEnv):
    def test_a_side_line_that_is_not_utf8_does_not_stop_later_writes(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1", "t": "x"})
        [f] = self.side_files()
        bad = f.read_bytes().replace(b'"x"', b'"\xff"')
        f.write_bytes(bad)
        ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
        self.assertTrue(ledger.append_once(self.p, {**RUN, "run_id": "r9"}))
        self.assertEqual(self.ids(), ["old", "n1", "r9"])
        self.assertEqual(self.side_files(), [])
        self.assertIn(bad.strip(), self.p.ledger.read_bytes())          # kept byte for byte, counted as unreadable
        self.assertEqual(ledger.unreadable_lines(self.p), 1)

    def test_a_row_the_ledger_refuses_is_refused_by_the_side_file_too(self):
        import os
        row = {"type": "note", "run_id": "s1", "cwd": os.fsdecode(b"/work/caf\xe9") if os.name != "nt" else "\udce9"}
        with self.assertRaises(UnicodeEncodeError):
            self.write_busy(ledger.append_event, row)
        self.assertEqual(self.side_files(), [])

    def test_any_failure_to_merge_leaves_the_new_row_written(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        with patch.object(ledger, "_merge_side", side_effect=RuntimeError("x")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
        self.assertEqual(self.ids(), ["old", "s1", "n1"])
        self.assertIn("could not be merged now (RuntimeError)", err.getvalue())

    def test_a_damaged_line_whose_file_stays_is_merged_once(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1", "t": "x"})
        [f] = self.side_files()
        f.write_bytes(f.read_bytes()[:-9] + b"\n")
        with patch.object(Path, "unlink", side_effect=PermissionError("open elsewhere")):
            for i in range(3):
                ledger.append_event(self.p, {"type": "note", "run_id": f"n{i}"})
        self.assertEqual(ledger.unreadable_lines(self.p), 1)
        self.assertEqual(self.ids(), ["old", "n0", "n1", "n2"])

    def test_the_side_file_stays_until_its_row_is_on_the_disk(self):
        import errno
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        with patch("ccx.ledger.os.fsync", side_effect=OSError(errno.EIO, "disk")), \
                patch("sys.stderr", new_callable=io.StringIO):
            ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
            ledger.append_event(self.p, {"type": "note", "run_id": "n1b"})      # merged already, still not on the disk
        self.assertEqual((len(self.side_files()), self.ids()), (1, ["old", "s1", "n1", "n1b"]))
        with patch("ccx.ledger.os.fsync", side_effect=OSError(errno.EINVAL, "no fsync here")):
            ledger.append_event(self.p, {"type": "note", "run_id": "n2"})
        self.assertEqual((self.side_files(), self.ids()), ([], ["old", "s1", "n1", "n1b", "n2"]))

    def test_a_copy_of_a_side_file_is_the_same_row(self):
        self.write_busy(ledger.append_event, {"type": "note", "run_id": "s1"})
        [f] = self.side_files()
        f.with_name(f.stem + " (conflict).jsonl").write_bytes(f.read_bytes())
        self.assertEqual(self.ids(), ["old", "s1"])
        ledger.append_event(self.p, {"type": "note", "run_id": "n1"})
        self.assertEqual(self.ids(), ["old", "s1", "n1"])


class TestTheWait(SideEnv):
    def test_a_hook_waits_a_moment_and_keeps_the_row_aside(self):
        from ccx import hookbudget, oslock
        with oslock.wait_lock(self.p, name="ledger.lock"), hookbudget.using(hookbudget.Budget(2.0)), \
                patch("sys.stderr", new_callable=io.StringIO):
            t0 = time.monotonic()
            ledger.append_event(self.p, EVENT)
            self.assertIsNone(ledger.append_once(self.p, {**RUN, "run_id": "r9"}))
        self.assertLess(time.monotonic() - t0, 1.9)
        self.assertEqual(self.ids(), ["old", "r1"])

    def test_a_file_system_without_locks_is_not_waited_for(self):
        import errno
        from ccx import oslock
        if __import__("os").name == "nt":
            self.skipTest("flock")
        with patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            t0 = time.monotonic()
            ledger.append_event(self.p, EVENT)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertNotIn("busy", err.getvalue())
        self.assertIn("no locks", err.getvalue())
        self.assertEqual(self.ids(), ["old", "r1"])

    def test_a_resume_goes_on_where_there_are_no_locks(self):
        import errno
        from ccx import archive, oslock
        if __import__("os").name == "nt":
            self.skipTest("flock")
        ran, rec = [], {"session_id": "s", "agent": "codex", "run_id": "r1"}
        with patch("fcntl.flock", side_effect=OSError(errno.ENOLCK, "no locks")):
            t0 = time.monotonic()
            archive.start_resumed(self.p, rec, lambda: ran.append(1))
            with self.assertRaises(oslock.NoLocks) as e, oslock.wait_lock(self.p):
                pass
        self.assertEqual((ran, rec["archive_restore_lock_timeout"]), ([1], True))
        self.assertIsInstance(e.exception, TimeoutError)        # what every caller of it already handles
        self.assertLess(time.monotonic() - t0, 5)


class TestReaderLines(SideEnv):
    def test_bad_lines_are_counted_as_records_does(self):
        bad = b'{"type": "verify", "run_id": "z\xff", "ok": true}\n{"type": "verify", "run_id": 7}\n'
        self.p.ledger.write_bytes(OLD + bad + b'{"type": "verify", "ru')     # the last line is still arriving
        plain, rd = viewreader.Reader(self.p), viewreader.Reader(self.p)
        plain.ledger_rows()
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "r1", "ok": True})
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": 7, "ok": True})       # run_id not a string
        self.assertIn("r1", ledger.last_verdicts(rd.ledger_rows()))
        self.assertEqual((plain.skipped[self.p.ledger], rd.skipped[self.p.ledger]), (2, 3))


class TestRepairFlow(SideEnv):
    def test_repair_apply_with_a_side_row(self):
        for i in (1, 2):
            folder = self.p.runs / f"r{i}"
            folder.mkdir(parents=True)
            attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5", "rung": "codex:gpt-5", "seconds": 1,
                       "usage": {"input_tokens": i * 100}}
            (folder / "run.json").write_text(json.dumps({"run_id": folder.name, "ts": i, "to": "codex",
                                                         "attempts": [attempt]}), encoding="utf-8")
        rows = [{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                {"run_id": "r2", "to": "codex", "usage": {"input": 200}}]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")
        self.write_busy(ledger.append_event, {"type": "verify", "run_id": "r1", "ok": True})
        out = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(out["runs_fixed"], 1)
        self.assertEqual(self.side_files(), [])
        got = ledger.rows(self.p)
        self.assertEqual([(r.get("type"), r["run_id"]) for r in got], [(None, "r1"), (None, "r2"), ("verify", "r1")])
        self.assertEqual(got[1]["usage"]["input"], 100)
        self.assertTrue(all("side_after" not in r and "side_anchor" not in r for r in got))
