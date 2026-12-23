"""#1056: a missing final newline must not swallow the next ledger row."""
import io
import json
import multiprocessing
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from ccx import ledger
from ccx.config import Paths
from test_ccx import Env

NL = os.linesep.encode()
OLD = b'{"run_id": "old"}'
RUN = {"run_id": "new", "attempts": []}
EVENT = {"type": "verify", "run_id": "event", "reason": "✓"}


def _write_event(hub, start):
    start.wait()
    ledger.append_event(Paths(hub), EVENT)


class TestLedgerAppend(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.p.state.mkdir(parents=True, exist_ok=True)

    def test_cut_off(self):
        half = b'{"run_id": "cut'
        self.p.ledger.write_bytes(half)
        ledger.append(self.p, RUN)
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["new"])
        self.assertTrue(self.p.ledger.read_bytes().startswith(half + NL))

    def test_complete_without_newline(self):
        self.p.ledger.write_bytes(OLD)
        ledger.append_event(self.p, EVENT)
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["old", "event"])

    def test_normal_bytes(self):
        for write, record, row in ((ledger.append, RUN, ledger._slim(RUN)),
                                   (ledger.append_event, EVENT, EVENT)):
            with self.subTest(writer=write.__name__):
                self.p.ledger.write_bytes(OLD + NL)
                write(self.p, record)
                self.assertEqual(self.p.ledger.read_bytes(), OLD + NL + json.dumps(row, ensure_ascii=False).encode() + NL)

    def test_lock_timeout(self):
        self.p.ledger.write_bytes(OLD)
        with patch("ccx.oslock.wait_lock") as lock, patch("sys.stderr", new_callable=io.StringIO) as err:
            lock.return_value.__enter__.side_effect = TimeoutError
            ledger.append_event(self.p, EVENT)
        lock.assert_called_once_with(self.p, name="ledger.lock", timeout=ledger.LOCK_WAIT_S)
        self.assertEqual(self.p.ledger.read_bytes(), OLD)              # #1679: kept in a side file, not appended
        self.assertEqual([r["run_id"] for r in ledger.rows(self.p)], ["old", "event"])
        [said] = err.getvalue().splitlines()
        self.assertTrue(said.startswith("ccx: ledger lock was busy, row kept in "), said)

    def test_write_timeout_is_not_retried(self):
        with patch("ccx.ledger.open_append") as opened:
            writer = opened.return_value.__enter__.return_value
            writer.write.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                ledger.append_event(self.p, EVENT)
            writer.write.assert_called_once()

    def test_concurrent_writers(self):
        start = Barrier(2, timeout=10)

        def write(writer, record):
            start.wait()
            writer(self.p, record)

        with ThreadPoolExecutor(max_workers=2) as pool:
            for i in range(20):
                with self.subTest(round=i):
                    self.p.ledger.write_bytes(OLD)
                    run = pool.submit(write, ledger.append, RUN)
                    event = pool.submit(write, ledger.append_event, EVENT)
                    run.result()
                    event.result()
                    self.check_concurrent_rows()

    def test_concurrent_processes(self):
        self.p.ledger.write_bytes(OLD)
        ctx = multiprocessing.get_context("spawn")
        start = ctx.Barrier(2, timeout=15)
        child = ctx.Process(target=_write_event, args=(self.hub, start))
        child.start()
        try:
            start.wait()
            ledger.append(self.p, RUN)
        finally:
            child.join(timeout=20)
            if child.is_alive():
                child.terminate()
                child.join()
        self.assertEqual(child.exitcode, 0)
        self.check_concurrent_rows()

    def check_concurrent_rows(self):
        data = self.p.ledger.read_bytes()
        self.assertTrue(data.endswith(NL))
        self.assertEqual(len(data.splitlines()), 3)
        self.assertCountEqual([json.loads(line)["run_id"] for line in data.splitlines()], ["old", "new", "event"])

    def test_run_after_cut_off(self):
        self.p.ledger.write_bytes(b'{"run_id":')
        result = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "read", "inspect a.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(json.loads(result.stdout)["run_id"], [r["run_id"] for r in ledger.rows(self.p) if not r.get("type")])
