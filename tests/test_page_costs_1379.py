"""#1379: what the page and `ccx now` read and work out grows with the records, not with their square, and each thing is
looked up once. The answers stay what they were."""
import json
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ccx import board, ledger, ui, ways
from ccx.config import Paths


def records(n: int, seed: int = 1) -> list[dict]:
    """Runs of which many review or go on from an earlier one, some both, some from one that is not there any more."""
    rnd, out = random.Random(seed), []
    for i in range(n):
        r = {"run_id": f"r{i}", "to": rnd.choice(("codex", "claude")), "mode": "write", "ts": i, "ok": True,
             "result": {"status": "done"}, "attempts": []}
        if i and rnd.random() < .5:
            base = f"r{rnd.randrange(max(0, i - 8), i)}" if rnd.random() < .9 else "gone"
            for key in rnd.choice((("review_of",), ("resumed_from",), ("resumed_from", "continued"),
                                   ("review_of", "resumed_from"))):
                r[key] = True if key == "continued" else base
        out.append(r)
    return out


def judged(p, recs, verdicts):
    rows = [{"type": "verify", "run_id": rid, **vote} for rid, vote in verdicts.items()]
    with mock.patch.object(ways, "_records", return_value=recs), mock.patch.object(ledger, "rows", return_value=rows) as read:
        pieces = {x["run_id"]: x for x in ways.pieces(p)}
        read.assert_called_once_with(p)
        return pieces


class TestWhoIsGoodAtWhat(unittest.TestCase):
    def test_a_run_id_that_is_a_number_is_followed_too(self):
        got = judged(None, [{"run_id": 5, "to": "codex"}, {"run_id": "b", "review_of": 5}], {"b": {"ok": True}})
        self.assertEqual((got[5]["judged"], got[5]["ok"]), (True, True))

    def test_twice_the_runs_cost_about_twice(self):
        looked = 0

        class Counted(dict):
            def get(self, *a):
                nonlocal looked
                looked += 1
                return super().get(*a)
        cost = []
        for n in (200, 400):
            looked = 0
            judged(None, [Counted(r) for r in records(n)], {})
            cost.append(looked)
        self.assertLess(cost[1], 3 * cost[0])


class TestTheHomePage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        before = set(threading.enumerate())

        def read_to_the_end():                          # what the page reads later: Windows removes no file that is open
            for t in set(threading.enumerate()) - before:
                t.join(30)
        self.addCleanup(read_to_the_end)
        t = Path(tmp.name)
        self.p, self.work = Paths(t / "hub"), t / "work"
        (self.work / ".git").mkdir(parents=True)
        patch = mock.patch.object(ui, "scratch_roots", return_value=[])       # this folder is a temporary one
        patch.start()
        self.addCleanup(patch.stop)
        for i, r in enumerate(records(40)):
            r |= {"ts": time.time() - 4000 + i, "state": "finished", "cwd": str(self.work), "lead_session": f"s{i // 9}"}
            r.pop("continued", None)
            d = self.p.runs / r["run_id"]
            d.mkdir(parents=True)
            (d / "run.json").write_text(json.dumps(r), encoding="utf-8")
            ledger.append(self.p, r)

    def test_a_folder_is_looked_up_once_and_every_run_is_in_one_piece(self):
        with mock.patch.object(ui, "project_root", wraps=ui.project_root) as asked:
            data = ui.collect(self.p, None, 7, quota_wait=False)
        self.assertEqual([c.args for c in asked.call_args_list].count((str(self.work),)), 1)
        tasks = [t for pr in data["projects"] for t in pr["tasks"]]
        self.assertEqual(sum(pc["rounds"] for t in tasks for pc in t["pieces"]), 40)
        self.assertGreater(max(pc["rounds"] for t in tasks for pc in t["pieces"]), 2)

    def test_every_run_is_with_the_one_it_goes_on_from_in_the_order_they_ran(self):
        want: dict[str, list[str]] = {}
        head: dict[str, str] = {}
        for r in records(40):
            base = r.get("review_of") or r.get("resumed_from")
            head[r["run_id"]] = head.get(base, r["run_id"])
            want.setdefault(head[r["run_id"]], []).append(r["run_id"])
        data = ui.collect(self.p, None, 7, quota_wait=False)
        pieces = [pc for pr in data["projects"] for t in pr["tasks"] for pc in t["pieces"]]
        self.assertEqual(sorted((pc["run_id"], pc["rounds"]) for pc in pieces),
                         sorted((ids[-1], len(ids)) for ids in want.values()))

    def test_a_record_with_an_empty_thing_for_its_folder_does_not_take_the_page(self):
        f = self.p.runs / "r0" / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "cwd": []}), encoding="utf-8")
        self.assertTrue(ui.collect(self.p, None, 7, quota_wait=False)["projects"])

    def server(self):
        srv = ui.UI(self.p, None)
        self.addCleanup(srv.httpd.server_close)
        srv.observe_runs()
        return srv

    def started_from_the_page(self):
        """A run the page started since: the row of its button, then its record."""
        ledger.append_event(self.p, {"type": "ui_command", "via": "ui", "run_id": "new", "ts": time.time()})
        d = self.p.runs / "new"
        d.mkdir()
        (d / "run.json").write_text(json.dumps({"run_id": "new", "to": "codex", "mode": "read", "state": "running",
                                                "ts": time.time(), "cwd": str(self.work)}), encoding="utf-8")

    def said(self):
        return [e.get("via") for e in board.entries(self.work) if e.get("run_id") == "new"]

    def test_looking_for_changed_runs_reads_only_what_was_added(self):
        srv = self.server()
        self.started_from_the_page()
        with mock.patch.object(ledger, "rows", side_effect=AssertionError("read again")), \
                mock.patch.object(ledger, "read_row", side_effect=AssertionError("from its start")):
            srv.observe_runs()              # what is added goes through the reader it got the first time
        self.assertEqual(self.said(), ["ui"])

    def test_a_ledger_held_by_another_program_is_asked_again_before_anything_is_said(self):
        srv = self.server()
        self.started_from_the_page()
        with mock.patch.object(srv.reader, "lines", side_effect=PermissionError("held")):
            srv.observe_runs()
        self.assertEqual(self.said(), [])
        srv.observe_runs()
        self.assertEqual(self.said(), ["ui"])

    def test_a_button_whose_row_still_waits_beside_a_held_ledger_is_waited_for(self):
        srv = self.server()
        with mock.patch.object(ledger.oslock, "wait_lock", side_effect=TimeoutError("busy")):
            self.started_from_the_page()                    # its row goes to a side file: the ledger stays as it was
        self.assertTrue(ledger.side_stamp(self.p))
        with mock.patch.object(ledger, "ordered_lines", side_effect=PermissionError("held")):
            srv.observe_runs()
        self.assertEqual((self.said(), srv.reader.skipped[self.p.ledger]), ([], 1))
        srv.observe_runs()
        self.assertEqual((self.said(), srv.reader.skipped[self.p.ledger]), (["ui"], 0))


if __name__ == "__main__":
    unittest.main()
