"""#1520: the session-start line counts waiting runs from a short-lived cache, not every run record each start."""
import json
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ccx import ui  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402


class TestWaitingCache(Env):
    def test_second_start_reads_no_run_record_until_the_ledger_changes_or_it_is_old(self):
        p = Paths(self.hub)
        with mock.patch.object(ui, "waiting", return_value=3) as counted:
            self.assertEqual(ui.waiting_hint(p), 3)
            self.assertEqual(ui.waiting_hint(p), 3)
            self.assertEqual(counted.call_count, 1)              # the second start used the cache
            p.ledger.parent.mkdir(parents=True, exist_ok=True)
            with open(p.ledger, "a", encoding="utf-8") as f:       # a verdict was recorded: count again
                f.write(json.dumps({"kind": "verdict"}) + "\n")
            counted.return_value = 2
            self.assertEqual(ui.waiting_hint(p), 2)
            self.assertEqual(counted.call_count, 2)
            self.assertEqual(ui.waiting_hint(p, ttl=0), 2)        # older than the limit: count again
            self.assertEqual(counted.call_count, 3)

    def test_a_broken_or_future_cache_is_counted_again(self):
        p = Paths(self.hub)
        f = p.state / "waiting-count.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        for bad in ("not json", json.dumps({"n": "7"}), json.dumps({"n": 7, "at": time.time() + 3600, "ledger": None})):
            f.write_text(bad, encoding="utf-8")
            with mock.patch.object(ui, "waiting", return_value=1) as counted:
                self.assertEqual(ui.waiting_hint(p), 1)
                self.assertEqual(counted.call_count, 1)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["n"], 1)
        self.assertEqual([x.name for x in f.parent.glob("waiting-count.json.*.tmp")], [])

    def test_session_start_uses_the_cache(self):
        with mock.patch.object(ui, "waiting_hint", return_value=4) as hinted, \
             mock.patch.object(ui, "waiting", side_effect=AssertionError("counted at start")):
            from types import SimpleNamespace
            from ccx.commands.memory import cmd_mem
            self.assertEqual(cmd_mem(SimpleNamespace(mem_cmd="delta", as_="claude", peek=True, full=False)), 0)
        self.assertEqual(hinted.call_count, 1)
