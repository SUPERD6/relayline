"""#1520: the session-start line counts waiting runs from a short-lived cache, not every run record each start."""
import json
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ccx import needsyou, ui  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


class TestWaitingCache(Env):
    def test_second_start_reads_no_run_record_until_the_ledger_changes_or_it_is_old(self):
        p = Paths(self.hub)
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        p.ledger.write_text(json.dumps({"kind": "run"}) + "\n", encoding="utf-8")   # a real hub has one already
        with mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(3))) as counted:
            self.assertEqual(ui.waiting_hint(p), 3)
            self.assertEqual(ui.waiting_hint(p), 3)
            self.assertEqual(counted.call_count, 1)              # the second start used the cache
            with open(p.ledger, "a", encoding="utf-8") as f:       # a verdict was recorded: count again
                f.write(json.dumps({"kind": "verdict"}) + "\n")
            counted.return_value = dict.fromkeys(range(2))
            self.assertEqual(ui.waiting_hint(p), 2)
            self.assertEqual(counted.call_count, 2)
            self.assertEqual(ui.waiting_hint(p, ttl=0), 2)        # older than the limit: count again
            self.assertEqual(counted.call_count, 3)

    def test_a_broken_or_future_cache_is_counted_again(self):
        p = Paths(self.hub)
        f = p.state / "waiting-count.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        book = None if not p.ledger.exists() else [p.ledger.stat().st_mtime_ns, p.ledger.stat().st_size]
        fresh = {"at": time.time(), "ledger": book}
        for bad in ("not json", json.dumps({"n": "7", **fresh}), json.dumps({"n": True, **fresh}),
                    json.dumps({"n": -2, **fresh}), json.dumps({"n": 7, "at": 10 ** 400, "ledger": book}),
                    json.dumps({"n": 7, "at": time.time() + 3600, "ledger": book})):
            f.write_text(bad, encoding="utf-8")
            with mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(1))) as counted:
                self.assertEqual(ui.waiting_hint(p), 1)
                self.assertEqual(counted.call_count, 1)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["n"], 1)
        self.assertEqual([x.name for x in f.parent.glob("waiting-count.json.*.tmp")], [])

    def test_a_failed_count_caches_nothing_so_the_next_start_counts_and_logs_again(self):
        p = Paths(self.hub)
        with mock.patch.object(needsyou, "waiting_runs", side_effect=RuntimeError("bad record")) as counted:
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    ui.waiting_hint(p)
            self.assertEqual(counted.call_count, 2)
        self.assertFalse((p.state / "waiting-count.json").exists())

    def test_a_deeply_nested_cache_is_counted_again(self):
        p = Paths(self.hub)
        f = p.state / "waiting-count.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        with mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(1))):
            self.assertEqual(ui.waiting_hint(p), 1)

    def test_a_failed_write_leaves_no_temp_file(self):
        import os
        p = Paths(self.hub)
        with mock.patch.object(needsyou, "waiting_runs", return_value=dict.fromkeys(range(5))), \
             mock.patch.object(os, "replace", side_effect=PermissionError("in use")):
            self.assertEqual(ui.waiting_hint(p), 5)
        self.assertEqual(list(p.state.glob("waiting-count.json*")), [])

    def test_session_start_uses_the_cache(self):
        from ccx import waitcount
        with mock.patch.object(waitcount, "waiting_count", return_value=(4, time.time())) as hinted, \
             mock.patch.object(needsyou, "waiting_runs", side_effect=AssertionError("counted at start")):
            from types import SimpleNamespace
            from ccx.commands.memory import cmd_mem
            self.assertEqual(cmd_mem(SimpleNamespace(mem_cmd="delta", as_="claude", peek=True, full=False)), 0)
        self.assertEqual(hinted.call_count, 1)
