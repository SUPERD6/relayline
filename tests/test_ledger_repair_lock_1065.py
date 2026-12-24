"""#1065: `repair --apply` rewrites the ledger under `ledger.lock`, so a row appended meanwhile is not lost."""
import argparse
import io
import json
import threading
from contextlib import redirect_stdout
from unittest.mock import patch

from ccx import ledger, ledger_repair
from ccx.ability import _lock
from ccx.commands import records
from ccx.config import Paths
from test_ccx import Env


class DeadStderr:
    def write(self, text):
        raise OSError("stderr is gone")

    def flush(self):
        raise OSError("stderr is gone")


class TestAppendFallback(Env):
    """The two follow-ups of #1062 on `_append_row`. #1679: without the lock the row goes to a side file, not the
    ledger."""
    EVENT = {"type": "verify", "run_id": "r9", "ok": True}

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.p.ledger.write_bytes(b'{"run_id": "old"}')          # no final newline: the row must not be glued on

    def check_row_written(self):
        self.assertEqual(self.p.ledger.read_bytes(), b'{"run_id": "old"}')     # not appended without the lock
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["old", "r9"])
        for f in ledger.side_dir(self.p).glob("*.jsonl"):                       # each subtest starts with none
            f.unlink()

    def test_lock_file_cannot_be_opened(self):
        with patch("ccx.oslock.wait_lock", side_effect=PermissionError("denied")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            ledger.append_event(self.p, self.EVENT)
        self.check_row_written()
        [said] = err.getvalue().splitlines()
        self.assertTrue(said.startswith("ccx: ledger lock could not be opened (PermissionError: denied), row kept in "),
                        said)

    def test_write_error_inside_the_lock_is_not_retried_without_it(self):
        with patch("ccx.ledger.open_append") as opened:
            opened.return_value.__enter__.return_value.write.side_effect = OSError("disk full")
            with self.assertRaises(OSError):
                ledger.append_event(self.p, self.EVENT)
            opened.return_value.__enter__.return_value.write.assert_called_once()

    def test_no_stderr_prints_nothing_to_stdout(self):
        with patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", None), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            lock.return_value.__enter__.side_effect = TimeoutError
            ledger.append_event(self.p, self.EVENT)
        self.check_row_written()
        self.assertEqual(out.getvalue(), "")

    def test_dead_stderr_does_not_raise(self):
        closed = io.StringIO()
        closed.close()
        for name, err in (("oserror", DeadStderr()), ("closed", closed)):
            for exc in (TimeoutError, PermissionError):
                with self.subTest(stderr=name, lock=exc.__name__):
                    self.p.ledger.write_bytes(b'{"run_id": "old"}')
                    with patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", err):
                        lock.return_value.__enter__.side_effect = exc
                        ledger.append_event(self.p, self.EVENT)
                    self.check_row_written()


class TestRepairLock(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.event = {"type": "verify", "run_id": "r1", "ok": True, "reason": "appended during repair"}
        for ts in (1, 2):
            folder = self.p.runs / f"r{ts}"
            folder.mkdir(parents=True)
            attempt = {"agent": "codex", "session_id": "s", "model": "gpt-5",
                       "rung": "codex:gpt-5", "seconds": 1, "usage": {"input_tokens": ts * 100}}
            record = {"run_id": folder.name, "ts": ts, "to": "codex", "attempts": [attempt]}
            (folder / "run.json").write_text(json.dumps(record), encoding="utf-8")
        rows = [{"run_id": "r1", "to": "codex", "usage": {"input": 100}},
                {"run_id": "r2", "to": "codex", "usage": {"input": 200}}]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="")

    def run_jsons(self):
        return [(self.p.runs / f"r{i}" / "run.json").read_bytes() for i in (1, 2)]

    def test_append_between_last_read_and_replace_is_kept(self):
        real, writers = ledger.replace, []

        def replace_after_append(tmp, dst):
            if dst == self.p.ledger and not writers:
                t = threading.Thread(target=ledger.append_event, args=(self.p, self.event))
                writers.append(t)
                t.start()
                t.join(1.0)         # no lock held: it is done at once; with the lock held it waits for repair
            real(tmp, dst)

        with patch("ccx.ledger.replace", replace_after_append):
            result = ledger_repair.repair(self.p, apply=True)
        writers[0].join(15)
        self.assertFalse(writers[0].is_alive())
        self.assertEqual(result["runs_fixed"], 1)
        self.assertNotIn("locked", result)
        rows = ledger.rows(self.p)
        self.assertIn(self.event["reason"], [r.get("reason") for r in rows])        # the appended row is still there
        r2 = next(r for r in rows if r.get("run_id") == "r2" and not r.get("type"))
        self.assertEqual(r2["usage"]["input"], 100)                                 # and so is the repair
        self.assertEqual(len(rows), 3)

    def test_busy_ledger_is_not_rewritten(self):
        before, runs = self.p.ledger.read_bytes(), self.run_jsons()
        with patch.object(ledger_repair, "REPAIR_LOCK_TIMEOUT", 0.2), _lock(self.p, name="ledger.lock"):
            result = ledger_repair.repair(self.p, apply=True)
        self.assertTrue(result["locked"])
        self.assertFalse(result["applied"])
        self.assertIn("again", result["next"])
        self.assertEqual(self.p.ledger.read_bytes(), before)
        self.assertEqual(self.run_jsons(), runs)
        self.assertEqual(list(self.p.state.glob("ledger.jsonl.*")), [])             # no backup, no half-written tmp
        out = ledger_repair.repair(self.p, apply=True)                                      # lock released: it works at once
        self.assertEqual(out["runs_fixed"], 1)
        self.assertNotIn("locked", out)

    def test_lock_file_cannot_be_opened(self):
        before, runs = self.p.ledger.read_bytes(), self.run_jsons()
        with patch("ccx.oslock.wait_lock", side_effect=PermissionError("denied")):
            result = ledger_repair.repair(self.p, apply=True)
        self.assertTrue(result["locked"])
        self.assertFalse(result["applied"])
        self.assertIn("could not be opened", result["note"])
        self.assertIn("PermissionError", result["note"])
        self.assertEqual(self.p.ledger.read_bytes(), before)
        self.assertEqual(self.run_jsons(), runs)

    def test_error_inside_the_lock_is_not_reported_as_locked(self):
        with patch("ccx.ledger._rewrite_ledger", side_effect=TimeoutError("slow disk")):
            with self.assertRaises(TimeoutError):
                ledger_repair.repair(self.p, apply=True)

    def test_busy_result_counts_unreadable_lines(self):
        with self.p.ledger.open("a", encoding="utf-8", newline="") as f:
            f.write('["private-marker"]\n')
        with patch.object(ledger_repair, "REPAIR_LOCK_TIMEOUT", 0.2), _lock(self.p, name="ledger.lock"):
            result = ledger_repair.repair(self.p, apply=True)
        self.assertTrue(result["locked"])
        self.assertEqual(result["unreadable_lines"], 1)
        self.assertNotIn("private-marker", json.dumps(result))

    def test_exit_code(self):
        for res, code in (({"locked": True}, 1), ({"applied": True}, 0)):
            with patch("ccx.commands.records.ledger_repair.repair", return_value=res), \
                    patch("ccx.commands.records.paths"), redirect_stdout(io.StringIO()):
                self.assertEqual(records.cmd_repair(argparse.Namespace(apply=True)), code)

    def test_dry_run_does_not_take_the_lock(self):
        before = self.p.ledger.read_bytes()
        with patch.object(ledger_repair, "REPAIR_LOCK_TIMEOUT", 0.2), _lock(self.p, name="ledger.lock"):
            result = ledger_repair.repair(self.p)
        self.assertEqual(result["runs_fixed"], 1)
        self.assertNotIn("locked", result)
        self.assertEqual(self.p.ledger.read_bytes(), before)

    def test_without_concurrency_result_is_unchanged(self):
        with patch("ccx.ledger.time.strftime", return_value="X"):
            result = ledger_repair.repair(self.p, apply=True)
        self.assertEqual(sorted(result), ["ae_after", "ae_before", "applied", "ledger_backup", "runs", "runs_fixed",
                                          "unreadable_lines"])
        lines = self.p.ledger.read_bytes().splitlines()
        self.assertEqual(json.loads(lines[0]), {"run_id": "r1", "to": "codex", "usage": {"input": 100}})
        self.assertEqual(json.loads(lines[1])["usage"]["input"], 100)
        self.assertEqual(len(lines), 2)
        self.assertEqual(result["unreadable_lines"], 0)
        self.assertTrue(self.p.ledger.with_name("ledger.jsonl.bak-X").exists())
