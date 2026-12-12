"""#1056: a missing final newline must not swallow the next ledger row."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from ccx import ledger
from ccx.config import Paths
from test_ccx import Env

NL = os.linesep.encode()
OLD = b'{"run_id": "old"}'
RUN = {"run_id": "new", "attempts": []}
EVENT = {"type": "verify", "run_id": "event", "reason": "✓"}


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

    def test_concurrent_writers(self):
        self.p.ledger.write_bytes(OLD)
        start = Barrier(2, timeout=10)

        def write(writer, record):
            start.wait()
            writer(self.p, record)

        with ThreadPoolExecutor(max_workers=2) as pool:
            run = pool.submit(write, ledger.append, RUN)
            event = pool.submit(write, ledger.append_event, EVENT)
            run.result()
            event.result()
        data = self.p.ledger.read_bytes()
        self.assertTrue(data.endswith(NL))
        self.assertCountEqual([json.loads(line)["run_id"] for line in data.splitlines()], ["old", "new", "event"])

    def test_run_after_cut_off(self):
        self.p.ledger.write_bytes(b'{"run_id":')
        result = self.ccx("run", "--from", "claude", "--tier", "T1", "--mode", "read", "inspect a.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(json.loads(result.stdout)["run_id"], [r["run_id"] for r in ledger.rows(self.p) if not r.get("type")])
