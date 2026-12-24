"""`[run] max_usd` holds every job, whichever command or connection starts it, and `[run] paid_daily_usd` what all agents
billed per token cost together in a day. Fake CLIs only."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import daymoney, jobcost, mcp_jobs, needsyou, queue as wq, receipt  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.request import Request  # noqa: E402
from test_one_account_day import HANG, Day  # noqa: E402
from test_queue_pipeline import QEnv  # noqa: E402

TINY = "0.0000001"
FAILS = f'"{sys.executable}" -c "raise SystemExit(1)"'


class TestOnePlace(unittest.TestCase):
    def test_who_gets_the_cap_of_the_settings(self):
        for more, want in (({}, 3), ({"caller": "ccx-review"}, None), ({"max_usd": 7}, 7), ({"caps_given": ("max_usd",)}, None)):
            req = Request(to="codex", brief="x", **more)
            jobcost.usual(req, {"run": {"max_usd": 3}})
            self.assertEqual(req.max_usd, want, more)
        req = Request(to="codex", brief="x")
        jobcost.usual(req, {"run": {"max_usd": 0}})
        self.assertIsNone(req.max_usd)

    def test_a_bad_amount_is_said(self):
        for bad in (-1, float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "0 .no limit. or a positive amount"):
                jobcost.usual(Request(to="codex", brief="x"), {"run": {"max_usd": bad}})


class TestQueue(QEnv):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)

    def add(self, *args):
        return self.q("add", "one", "--brief", "one", "--to", "codex", "--mode", "read", *args)["id"]

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def one(self, out, i):
        return next(x for x in out["ran"] if x["id"] == i)

    def set(self, usd):
        self.assertEqual(self.ccx("config", "set", "run.max_usd", usd).returncode, 0)

    def test_a_piece_at_its_cap_waits_for_the_person(self):
        self.set(TINY)
        i = self.add("--check", FAILS)
        self.q("run", "--from", "claude")
        it = self.item(i)
        self.assertEqual((it["status"], it["why"], it.get("failures")), ("blocked", "stopped", 0), it)
        self.assertIn("its spending cap is used up ($", it["cap_hit"]["said"])
        n = len(self.calls())
        self.q("run", "--from", "claude")                                # not by itself
        said = json.dumps(self.q("run", "--from", "claude", "--retry", i))      # nor by its name alone: nothing is left
        self.assertIn(f"`ccx q run --retry {i}` --max-usd N goes on with it", said)
        self.assertEqual((len(self.calls()), self.item(i)["status"]), (n, "blocked"))
        self.q("run", "--from", "claude", "--retry", i, "--max-usd", "5")
        self.assertGreater(len(self.calls()), n)
        last = json.loads((self.p.runs / self.item(i)["run"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((last["max_usd_cap"], last["caps_given"]), (5, ["max_usd"]))
        self.assertAlmostEqual(last["max_usd_chain"][0], it["cost_usd"], places=5)
        self.assertEqual((self.item(i)["max_usd"], self.item(i).get("cap_hit")), (5, None))

    def test_the_pages_and_the_receipt_name_the_queues_command(self):
        rec = {"run_id": "r", "kind": "max_usd", "label": "q:q1", "parent_run": "q-1", "cwd": str(self.work), "to": "codex", "state": "finished", "tier": "T1", "mode": "read", "ok": False,
               "max_usd": {"cap": 1, "spent": 1.1, "stopped_before": "review"}, "attempts": []}
        for day, more in ((None, " --max-usd N"), ({"with": ["dsh"], "daily_usd": 1}, "")):
            rec["max_usd"]["day"] = day
            got = [b["cmd"] for b in needsyou._asks(rec, None, 0, None)["buttons"]]
            self.assertTrue(got[-1].endswith(f"run --retry q1{more}"), got)
            self.assertIn("run --retry q1", receipt.compact(rec)["hint"])

    def test_every_run_of_a_piece_counts(self):
        i = self.add("--check", FAILS)
        self.q("run", "--from", "claude")
        self.assertEqual(self.item(i)["status"], "todo")                 # no cap: as before
        n, cost = len(self.calls()), self.item(i)["cost_usd"]
        self.set(str(cost / 2))
        self.q("run", "--from", "claude")
        self.assertEqual((len(self.calls()), self.item(i)["status"], self.item(i)["why"]), (n, "blocked", "stopped"))

    def test_a_bad_amount_starts_nothing(self):
        i = self.add()
        r = self.ccx("q", "run", "--from", "claude", "--max-usd", "-1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.item(i)["status"], "todo")


class TestTotal(Day):
    def total(self, usd):
        f = self.hub / "ccx" / "tiers.toml"
        f.write_text(f.read_text(encoding="utf-8") + f"[providers.glm]\ndaily_usd = 1\n[run]\npaid_daily_usd = {usd}\n", encoding="utf-8")
        self.env["ZAI_API_KEY"] = "k"

    def test_two_accounts_share_the_total(self):
        self.cap(1)
        self.total(1.2)
        self.assertAlmostEqual(self.left()[0], 1)                         # its own is less
        rec = self.rec(self.run_by("dsh", "--max-usd", "0.9")["run_id"])
        cost = rec["attempts"][0]["ae_usd"]
        for who, want in (("deepseek", 1 - cost), ("glm", min(1, 1.2 - cost))):
            self.assertAlmostEqual(self.left(who)[0], want, places=6)
        self.assertEqual(self.left("claude"), (None, ""))                 # a subscription costs nothing more

    def test_at_the_total_nothing_starts_and_it_says_so(self):
        self.cap(1)
        self.total(0.0001)
        rid = self.run_by("dsh")["run_id"]
        self.assertGreater(self.rec(rid)["attempts"][0]["ae_usd"], 0.0001)
        rest, why = self.left("glm")
        self.assertLess(rest, 0)
        self.assertIn("run.paid_daily_usd = 0.0001, shared by", why)
        n = len(self.calls())
        self.ccx(*self.argv("glm"))
        self.assertEqual(len(self.calls()), n)

    def test_a_run_is_stopped_midway_at_its_part_of_the_total(self):
        self.cap(100)
        self.total(0.0001)
        rec = self.rec(self.run_by("deepseek", "--model", "deepseek-flash", **HANG)["run_id"])
        self.assertEqual((rec["kind"], rec["max_usd"]["day"]["setting"]), ("max_usd", "run.paid_daily_usd"))
        self.assertIn("(run.paid_daily_usd = 0.0001)", rec["error"])

    def test_without_a_cap_of_its_own_the_total_holds(self):
        cfg = {"providers": {"x": {"agent": "claude", "env": {}}}, "run": {"paid_daily_usd": 2}}
        self.assertEqual([x[0] for x in daymoney.limits(cfg, "x")], [2.0])
        self.assertEqual(daymoney.limits({**cfg, "run": {"paid_daily_usd": 0}}, "x"), [])


class TestConnection(Day):
    def test_the_entry_first_then_the_settings_then_two(self):
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p = self.p
        for own, setting, want in ((3.0, 10, 3), (None, 10, 10), (None, 0, 2)):
            jobs._max_usd = own
            with mock.patch("ccx.config.load_config", return_value={"run": {"max_usd": setting}}):
                self.assertEqual(jobs.max_usd, want)


if __name__ == "__main__":
    unittest.main()
