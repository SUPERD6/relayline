"""`daily_usd` caps what all agents that spend from one account billed per token cost together, and a run takes its part of
the day before it starts (ccx/daymoney.py). Fake CLIs only."""
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import daymoney, ledger, livecap, metering, needsyou, plan, queue, recover, snapshots  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import LimitWrong, Paths, daily_cap, load_config, paid_total  # noqa: E402
from test_live_cap_1616 import OTHERS  # noqa: E402
from test_ccx import Env  # noqa: E402

THREE = ["deepseek", "deepseek-codex", "dsh"]
KEY = "sk-this-is-nobodys-key"
HANG = {"FAKE_STATUS": "hang", "FAKE_HANG_S": "60", "FAKE_TRANSCRIPT_OUT": "900"}


class Day(Env):
    def setUp(self):
        super().setUp()
        self.env.update(OTHERS, DEEPSEEK_API_KEY=KEY)
        self.p = Paths(self.hub)

    def cap(self, usd, more=""):
        """The same daily_usd for the three names, so that runs may take `usd` of it (daymoney.SPARE is kept back); `more` goes
        into [providers.deepseek]."""
        usd /= 0.75
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"[providers.deepseek]\ndaily_usd = {usd}\n{more}\n[providers.deepseek-codex]\ndaily_usd = {usd}\n"
                     f"[pay_per_token.dsh]\ndaily_usd = {usd}\n", encoding="utf-8")

    def fresh(self):
        """No run has been today."""
        self.p.ledger.unlink(missing_ok=True)
        for f in self.p.runs.glob("*/run.json"):
            f.unlink()

    def argv(self, who, *extra):
        return ["run", "--from", "user", "--to", who, "--mode", "read", "--force", "--new", "--review", "off", *extra, "look at a.py"]

    def go(self, *argv, **env):
        r = self.ccx(*argv, env=env)
        self.err = r.stderr
        self.assertNotIn(KEY, r.stdout + r.stderr)
        try:
            return json.loads(r.stdout)
        except ValueError:
            self.fail(r.stdout + r.stderr)

    def run_by(self, who, *extra, **env):
        return self.go(*self.argv(who, *extra), **env)

    def rec(self, rid):
        return ledger.load_run(self.p, rid)

    def put(self, rec):
        f = self.p.runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps(rec), encoding="utf-8")
        return f

    def cfg(self):
        return load_config(self.p)

    def left(self, who="deepseek"):
        return daymoney.left(self.p, self.cfg(), who)

    def answered(self, rec):
        """The run's agent has its answer in its own session file."""
        return any(f.read_bytes().count(b"\n") == 2 for f in self.home_claude.glob(f"projects/*/{rec.get('session_id')}.jsonl"))

    def start(self, *argv, **env):
        """The same in the background: (process, its run's folder once its agent works). With HANG its ccx has then
        noted the session and the agent has written its one answer down: it prints nothing more, so it stays also when nobody
        reads its output (#1957)."""
        before = {d.name for d in self.p.runs.iterdir()} if self.p.runs.exists() else set()
        child = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *argv], cwd=self.work, env={**self.env, **env},
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.addCleanup(lambda: (child.poll() is None and child.kill(), child.communicate()))
        end = time.monotonic() + 40
        while time.monotonic() < end and child.poll() is None:
            for d in self.p.runs.iterdir() if self.p.runs.exists() else ():
                rec = ledger.look_record(d / "run.json")[0] or {}
                if d.name not in before and rec.get("pid") and ("FAKE_TRANSCRIPT_OUT" not in env or self.answered(rec)):
                    return child, d.name
            time.sleep(0.1)
        self.fail("its agent did not start")


class TestAccount(Day):
    def test_told_by_the_names_in_the_settings(self):
        cfg = self.cfg()
        for who in THREE:
            self.assertEqual(daymoney.account(cfg, who), THREE)
        for who in ("kimi", "glm", "qwen", "openrouter"):
            self.assertEqual(daymoney.account(cfg, who), [who])

    def test_another_key_at_the_same_address_is_the_same_account_until_said_otherwise(self):
        self.cap(1, 'env = { ANTHROPIC_BASE_URL = "https://API.deepseek.com/anthropic", ANTHROPIC_API_KEY = "$MY_OTHER_KEY" }')
        self.assertEqual(daymoney.account(self.cfg(), "deepseek"), THREE)
        self.cap(1, 'account = "mine"')
        self.assertEqual(daymoney.account(self.cfg(), "deepseek"), ["deepseek"])
        self.assertEqual(daymoney.account(self.cfg(), "dsh"), THREE[1:])

    def test_a_key_that_pays_for_something_else_joins_nobody(self):
        cfg = self.cfg()
        for who, env in (("kimi", {}), ("glm", {"ANTHROPIC_BASE_URL": "https://[bad"})):
            cfg["providers"][who] = {**cfg["providers"][who], "env": {**cfg["providers"][who]["env"], "TAVILY_API_KEY": "$TAVILY_API_KEY", **env}}
        self.assertEqual([daymoney.account(cfg, who) for who in ("kimi", "glm", "dsh")], [["kimi"], ["glm"], THREE])

    def test_ccx_agents_says_who_shares(self):
        rows = {r["agent"]: r for r in self.go("agents")["agents"]}
        self.assertEqual(rows["dsh"]["daily_usd_shared_with"], THREE[:2])
        self.assertNotIn("daily_usd_shared_with", rows["kimi"])


class TestNoLimitWritten(Day):
    """A provider of the person's own whose settings name no daily_usd: what the manual says it is holds."""
    def mine(self, more=""):
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('[providers.mine]\nagent = "claude"\nenv = { ANTHROPIC_BASE_URL = "https://mine.invalid", ANTHROPIC_API_KEY = "$MINE_KEY" }\n'
                     + more, encoding="utf-8")

    def test_it_is_held_to_the_usual_one(self):
        self.env["MINE_KEY"] = KEY
        self.mine('prices.dear = { input = 9000, cached = 9000, output = 9000 }\n')
        self.assertEqual({r["agent"]: r for r in self.go("agents")["agents"]}["mine"]["daily_usd"], 1)
        self.assertEqual(self.left("mine"), (0.75, ""))
        rec = self.rec(self.run_by("claude", "--provider", "mine", "--model", "dear")["run_id"])
        self.assertEqual((rec["day_part"]["usd"], rec["day_part"]["daily_usd"]), (0.375, 1))
        self.assertGreater(rec["attempts"][0]["ae_usd"], 1)
        before = self.calls()
        r = self.ccx(*self.argv("claude", "--provider", "mine", "--model", "dear"))
        self.assertIn("mine: today's budget is used up (daily_usd = 1, 25% of it kept for a request on its way;", r.stdout + r.stderr)
        self.assertEqual(self.calls(), before)
        self.mine('prices.dear = { input = 9000, cached = 9000, output = 9000 }\ndaily_usd = 5000\n')
        self.assertEqual(daymoney.limits(self.cfg(), "mine")[0][0], 5000)

    def test_what_is_no_limit_starts_nothing(self):
        self.env["MINE_KEY"] = KEY
        priced = 'prices.dear = { input = 9000, cached = 9000, output = 9000 }\n'
        for raw in ("inf", "-inf", "nan", "1e999", "1e300", "10000.01", "-1", "true"):
            with self.subTest(raw):
                self.mine(f"{priced}daily_usd = {raw}\n")
                r = self.ccx(*self.argv("claude", "--provider", "mine", "--model", "dear"))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("is not a limit for a day: write a number of USD from 0 to 10000", r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
        for raw in ("inf", "nan", "1e300", "-1", "true", "false"):
            with self.subTest(total=raw):
                self.mine(f"{priced}daily_usd = 1\n[run]\npaid_daily_usd = {raw}\n")
                for argv in (self.argv("claude", "--provider", "mine", "--model", "dear"), ["agents"]):
                    r = self.ccx(*argv)
                    self.assertIn("is not a limit for a day", r.stdout + r.stderr)
                    self.assertNotIn("Traceback", r.stderr)
        for price in ("-9000", "nan", "inf"):
            with self.subTest(price=price):                        # it would take from what the others spent
                self.mine(f"prices.dear = {{ input = {price}, cached = 1, output = 1 }}\n")
                self.assertNotEqual(self.ccx(*self.argv("claude", "--provider", "mine", "--model", "dear")).returncode, 0)
        self.assertFalse([c for c in self.calls() if c["prompt"]])

    def test_one_that_is_wrong_holds_up_only_its_own_agent(self):
        self.mine('daily_usd = inf\n')
        rows = {r["agent"]: r for r in self.go("agents")["agents"]}
        self.assertIn("mine: daily_usd = inf is not a limit", rows["mine"]["daily_usd_wrong"])
        self.assertEqual(rows["deepseek"]["daily_usd"], 1)
        self.assertIn("mine: daily_usd = inf is not a limit", self.ccx("doctor", "--verbose").stdout)
        two = [{"agent": "mine", "model": "x"}, {"agent": "codex", "model": "gpt-6-luna"}]
        self.assertEqual([x["agent"] for x in plan._within_budget(self.p, self.cfg(), two)], ["codex"])
        with self.assertRaisesRegex(plan.NoRungLeft, "is not a limit"):            # not a try of a piece of a queue
            plan._within_budget(self.p, self.cfg(), two[:1])

    def test_a_module_with_a_wrong_one_counts_as_when_it_started(self):
        with mock.patch.object(daymoney, "MODULES", ("mod",)), \
                mock.patch.object(daymoney, "unknown_run_usd", side_effect=LimitWrong("mod: daily_usd = inf is not a limit")):
            self.assertEqual(daymoney._unsaid({}, "mod", 0.7), 0.7)

    def test_a_piece_of_a_queue_has_not_failed_by_it(self):
        self.cap(1)
        f = self.hub / "ccx" / "tiers.toml"
        f.write_text(f.read_text(encoding="utf-8").replace("[pay_per_token.dsh]", "[run]\npaid_daily_usd = nan\n[pay_per_token.dsh]"), encoding="utf-8")
        self.ccx("q", "add", "t", "--to", "deepseek", "--mode", "read")
        self.ccx("q", "run", "--from", "user")
        it = queue.load(self.work)["items"]["q1"]
        self.assertEqual((it["status"], it["failures"]), ("todo", 0))
        self.assertIn("is not a limit for a day", it["summary"])

    def test_only_an_absent_or_numeric_zero_total_means_no_total(self):
        for cfg in ({}, {"run": {}}, {"run": {"paid_daily_usd": 0}}, {"run": {"paid_daily_usd": 0.0}}):
            with self.subTest(cfg=cfg):
                self.assertEqual(paid_total(cfg), 0.0)
        for value in (False, True, None, "", [], {}, "0", "2.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(LimitWrong, r"\[run\] paid_daily_usd"):
                    paid_total({"run": {"paid_daily_usd": value}})
        with self.assertRaisesRegex(LimitWrong, "paid_daily_usd"):
            paid_total({"run": False})

    def test_none_and_the_highest_are_limits(self):
        for raw, usd in (("0", 0), ("10000", 10000)):
            self.mine(f"daily_usd = {raw}\n[run]\npaid_daily_usd = {raw}\n")
            self.assertEqual((daily_cap(self.cfg(), "mine"), paid_total(self.cfg())), (usd, usd))

    def test_a_model_without_a_price_does_not_start(self):
        self.env["MINE_KEY"] = KEY
        self.mine()
        r = self.ccx(*self.argv("claude", "--provider", "mine", "--model", "dear"))
        self.assertIn("mine: no price for model 'dear'", r.stdout + r.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_subscription_has_none(self):
        self.assertEqual([daymoney.limits(self.cfg(), who) for who in ("claude", "codex")], [[], []])

    def test_what_is_no_table_is_refused_in_words(self):
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        for table, who, value, asked in (("pay_per_token", "dsh", "false", "dsh"), ("pay_per_token", "codex", "false", "codex"),
                                         ("pay_per_token", "dsh", "1.0", "deepseek"), ("providers", "glm", "true", "deepseek")):
            with self.subTest(who=who, value=value, asked=asked):
                f.write_text(f"[{table}]\n{who} = {value}\n", encoding="utf-8")
                for r in (self.ccx(*self.argv(asked)), *([self.ccx("agents")] if who != "codex" else [])):
                    self.assertIn(f"[{table}] {who} = {value.capitalize()} is not a table", r.stdout + r.stderr)
                    self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_one_that_reports_only_at_its_end_says_so(self):
        self.env["MINE_KEY"] = KEY
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('[providers.mine]\nagent = "gemini"\nenv = { GEMINI_API_KEY = "$MINE_KEY" }\n'
                     'prices.flash = { input = 1, cached = 1, output = 1 }\n', encoding="utf-8")
        r = self.ccx(*self.argv("gemini", "--provider", "mine", "--model", "flash", "--dry-run"))
        self.assertEqual(json.loads(r.stdout)["max_usd_late"]["agents"], ["mine"], r.stdout)
        self.assertIn("daily_usd cannot stop mine while it works", json.loads(r.stdout)["max_usd_late"]["note"])


class TestTogether(Day):
    def test_what_one_spent_is_gone_for_the_others(self):
        self.cap(1)
        a = self.run_by("deepseek", "--model", "deepseek-flash")
        cost = self.rec(a["run_id"])["attempts"][0]["ae_usd"]
        self.assertGreater(cost, 0)
        for who in THREE:
            self.assertAlmostEqual(self.left(who)[0], 1 - cost, places=6)
        self.cap(cost)                               # as if that had been all
        before = self.calls()
        for who in THREE[1:]:
            r = self.ccx(*self.argv(who, "--model", "deepseek-flash"))
            self.assertIn("today's budget is used up", r.stdout + r.stderr)
            self.assertIn("shared by deepseek, deepseek-codex, dsh", r.stdout + r.stderr)
        self.assertEqual(self.calls(), before)       # nobody was started

    def test_part_of_the_day(self):
        self.cap(1)
        for flags, usd in (((), 0.5), (("--max-usd", "0.3"), 0.3), (("--max-usd", "7"), 1), (("--max-usd", "0"), 0.5), (("--max-usd", "0.3", "--usual-cap"), 0.3),
                           (("--max-usd", "7", "--usual-cap"), 0.5)):
            with self.subTest(flags):
                self.fresh()
                part = self.rec(self.run_by("dsh", *flags, CCX_CAUSED_BY="ai:claude")["run_id"])["day_part"]
                self.assertEqual((part["usd"], part["with"], part["held"], part["daily_usd"]), (usd, THREE, False, 1 / 0.75))

    def test_a_cap_kept_from_the_run_before_counts_as_it_was_given(self):
        """A connection's `--max-usd 2` is on every job it starts: that asks for no more of the day than any other job."""
        self.cap(1)
        for flags, more, cap in ((("--max-usd", "0.9"), True, 0.9), (("--max-usd", "0.9", "--usual-cap"), False, 0.9),
                                 (("--max-usd", "0"), False, None)):
            with self.subTest(flags):
                self.fresh()
                rec = self.rec(self.go("resume", self.run_by("dsh", *flags, CCX_CAUSED_BY="ai:claude")["run_id"], "go on")["run_id"])
                self.assertEqual((rec.get("max_usd_cap"), rec["day_part"]["usd"] > 0.6), (cap, more))

    def test_a_stop_midway_can_go_on(self):
        for who, model in (("deepseek", ("--model", "deepseek-flash")), ("deepseek-codex", ("--model", "deepseek-flash")), ("dsh", ())):
            with self.subTest(who):
                self.fresh()
                self.cap(0.0002)
                t0 = time.monotonic()
                out = self.run_by(who, *model, **HANG)
                self.assertLess(time.monotonic() - t0, 40)
                self.assertEqual((out["ok"], out["kind"], out["max_usd"]["stopped_before"]), (False, "max_usd", "rest of the attempt"))
                self.assertIn("today's money", out["hint"])
                self.assertNotIn("--max-usd", out["hint"])
                self.assertIn(f"ccx resume {out['run_id']}", out["hint"])
                rec = self.rec(out["run_id"])
                self.assertEqual((len(rec["attempts"]), rec["day_part"]["usd"], rec.get("max_usd_cap")), (1, 0.0001, None))
                self.assertEqual(needsyou._act(rec, None, time.time(), None)["why"], ["w_day_money", {"cap": f"daily_usd = {0.0002 / 0.75}"}])
                self.cap(1)                          # the next day, or more money: the old part does not hold it
                on = self.go("resume", out["run_id"], "go on")
                self.assertTrue(on["ok"], on)
                self.assertGreater(self.rec(on["run_id"])["day_part"]["usd"], 0.4)

    def test_a_quarter_is_kept_for_the_request_on_its_way(self):
        self.cap(1.5)                                # daily_usd = 2
        rec = self.rec(self.run_by("dsh", "--max-usd", "9")["run_id"])
        self.assertEqual((rec["day_part"]["usd"], rec["day_part"]["daily_usd"]), (1.5, 2))       # stopped there while it works
        f = self.put({**rec, "attempts": [{**rec["attempts"][0], "ae_usd": 1.5}]})
        self.p.ledger.unlink()
        rest, why = self.left()
        self.assertEqual((rest, "daily_usd = 2, shared by deepseek, deepseek-codex, dsh, 25% of it kept" in why), (0, True), why)
        _, no = daymoney.take(self.p, self.cfg(), "deepseek", {"run_id": "x", "attempts": []}, lambda: self.fail("it took a part"))
        self.assertEqual((no["cap"], no["spent"]), (2, 1.5))
        f.write_text(json.dumps({**rec, "attempts": [{**rec["attempts"][0], "ae_usd": 1.49}]}), encoding="utf-8")
        self.assertAlmostEqual(self.left()[0], 0.01)

    def test_what_it_cost_before_another_agent_took_over_counts(self):
        """The part in the record is then the other account's, or there is none."""
        self.cap(1)
        rec = self.rec(self.run_by("dsh")["run_id"])
        self.p.ledger.unlink()
        del rec["day_part"]
        (self.p.runs / rec["run_id"] / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertAlmostEqual(self.left()[0], 1 - rec["attempts"][0]["ae_usd"], places=6)

    def test_unknown_cost_counts_as_the_part_that_day(self):
        self.cap(1)
        out = self.run_by("dsh")
        rec = self.rec(out["run_id"])
        rec["attempts"][0].update(ae_usd=None, usage={}, usage_partial=True)
        row = ledger._slim(rec)
        self.assertNotIn("day_lost", row)
        rec["day_part"]["held"] = True                 # as it was when the attempt ended
        daymoney.give(rec)
        row = ledger._slim(rec)
        self.assertEqual(row["day_lost"], [{"with": THREE, "usd": 0.5}])
        self.p.ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.assertAlmostEqual(self.left()[0], 0.5)
        self.assertEqual(self.rec(self.run_by("dsh")["run_id"])["day_part"]["usd"], 0.25)
        self.fresh()
        self.p.ledger.write_text(json.dumps({**row, "day_ts": ledger.midnight() - 5}) + "\n", encoding="utf-8")
        self.assertAlmostEqual(self.left()[0], 1)

    def test_an_attempt_of_unknown_cost_does_not_end_the_run(self):
        """The next one takes a new part, and what went wrong is still said."""
        self.cap(1)
        rec = {"run_id": "x", "attempts": []}
        took = lambda: daymoney.take(self.p, self.cfg(), "dsh", rec, lambda: None)  # noqa: E731
        self.assertEqual(took()[0]["cap"], 0.5)
        rec["attempts"].append({"agent": "dsh", "ae_usd": None, "usage_partial": True})
        daymoney.give(rec)
        self.assertEqual((rec["day_part"]["lost"][0]["usd"], took()[0]["cap"]), (0.5, 0.25))
        rec["attempts"].append({"agent": "dsh", "ae_usd": 0.05})
        daymoney.give(rec)
        got, _ = took()                                    # the same part again, less what that one cost
        self.assertEqual((got["cap"], got["spent"], rec["day_part"]["lost"][0]["usd"]), (0.25, 0.05, 0.5))
        rec["attempts"].append({"agent": "dsh", "ae_usd": 0.2})
        daymoney.give(rec)
        got, no = took()
        self.assertEqual((got, no["cap"], no["spent"]), (None, 0.25, 0.25))
        self.assertAlmostEqual(daymoney.left(self.p, self.cfg(), "dsh", rec)[0], 0.25)

    def test_with_nothing_left_the_ladder_goes_on_with_another_agent(self):
        """Both run on the same fake, which ends without saying what it cost."""
        self.cap(1)
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8") as f:
            f.write("[defaults]\nmax_escalations = 3\n")
        out = self.run_by("deepseek", "--model", "deepseek-flash", "--effort", "low", "--max-usd", "1", FAKE_STATUS="vanish")
        rec = self.rec(out["run_id"])
        self.assertEqual([a["agent"] for a in rec["attempts"]][:2], ["deepseek", "claude"], self.err)
        self.assertIn("is not known, so all it was given counts); going on with claude:", self.err)
        self.assertNotIn("max_usd", rec)

    def test_a_run_at_work_on_something_else_counts_yesterdays_money_for_yesterday(self):
        self.cap(1)
        rec = self.rec(self.run_by("dsh")["run_id"])
        cost = rec["attempts"][0]["ae_usd"]
        for till, rest in ((ledger.midnight() - 60, 1), (time.time(), 1 - cost)):
            self.fresh()
            rec.update(state="running", ccx_pid=os.getpid(), ccx_start=None, ts=ledger.midnight() - 600)
            rec["day_part"]["till"] = till
            self.put(rec)
            self.assertAlmostEqual(self.left()[0], rest, places=6)

    def test_a_full_disk_settles_it(self):
        from ccx import delegate, diskroom
        self.cap(1)
        rec = self.rec(self.run_by("dsh")["run_id"])
        self.fresh()
        for lock in (self.p.runs / rec["run_id"]).glob("final.lock*"):
            lock.unlink()
        beat = delegate._Beat()
        beat.room, beat.unlisted = diskroom.Room(self.p.runs / rec["run_id"]), True
        rec["day_part"].update(held=True, n=0, since=ledger.midnight() - 60)
        beat.record = {**rec, "attempts": [], "state": "running", "current": {
            "n": 0, "agent": "dsh", "model": "deepseek-flash", "t0": time.time()}}
        got = delegate._full_disk_end(self.p, beat, OSError(28, "full"))
        self.assertEqual((got["day_part"]["held"], got["day_part"]["lost"][0]["usd"]), (False, 0.5))
        self.assertAlmostEqual(self.left()[0], 0.5)

    def test_across_midnight_it_counts_for_the_day_it_was_spent_on(self):
        self.cap(1)
        rec = self.rec(self.run_by("dsh")["run_id"])
        cost = rec["attempts"][0]["ae_usd"]
        rec["ts"] = ledger.midnight() - 60
        for row in (True, False):
            self.fresh()
            if row:
                self.p.ledger.write_text(json.dumps(ledger._slim(rec)) + "\n", encoding="utf-8")
            else:
                (self.p.runs / rec["run_id"] / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            self.assertAlmostEqual(self.left()[0], 1 - cost, places=6)

    def test_an_ended_run_whose_row_is_not_there_yet_counts_once(self):
        self.cap(1)
        cost = self.rec(self.run_by("dsh")["run_id"])["attempts"][0]["ae_usd"]
        whole = self.left()[0]
        self.assertAlmostEqual(whole, 1 - cost, places=6)
        self.p.ledger.unlink()
        self.assertAlmostEqual(self.left()[0], whole, places=6)


class TestReadWhileItWorks(Day):
    """Codex on an account billed per token: its session file says what it has used (#1616)."""
    def test_a_question_is_stopped_at_its_part(self):
        self.cap(0.0002)
        t0 = time.monotonic()
        out = self.go("ask", "--from", "user", "--to", "deepseek-codex", "--model", "deepseek-flash", "look", **HANG)
        self.assertLess(time.monotonic() - t0, 40)
        self.assertEqual((out["ok"], out["kind"]), (False, "max_usd"), out)
        self.assertNotIn("--ephemeral", self.calls()[-1]["argv"])                   # that keeps no such file
        self.assertIs(self.rec(out["run_id"])["session_kept"], True)                # so `ccx archive` looks after it
        self.go("ask", "--from", "user", "--to", "codex", "look")
        self.assertIn("--ephemeral", self.calls()[-1]["argv"])                      # a subscription's leaves none, as before

    def test_with_a_home_of_its_own(self):
        own = self.hub.parent / "own-codex"
        own.mkdir(exist_ok=True)
        self.cap(0.0002)
        f = self.hub / "ccx" / "tiers.toml"
        text = f.read_text(encoding="utf-8").replace("[providers.deepseek-codex]\n", f"[providers.deepseek-codex]\nenv.CODEX_HOME = {json.dumps(str(own))}\n")
        f.write_text(text, encoding="utf-8")
        t0 = time.monotonic()
        out = self.run_by("deepseek-codex", "--model", "deepseek-flash", **HANG)
        self.assertTrue(list(own.rglob("rollout-*.jsonl")), "it wrote elsewhere")
        self.assertLess(time.monotonic() - t0, 40)
        self.assertEqual(out["kind"], "max_usd", out)
        self.assertGreater(self.rec(out["run_id"])["attempts"][0]["ae_usd"], 0)


class TestHeld(Day):
    def test_a_record_nobody_can_read_holds_all_of_the_day(self):
        self.cap(1)
        child, rid = self.start(*self.argv("deepseek", "--model", "deepseek-flash"), FAKE_STATUS="hang", FAKE_HANG_S="60")
        f = self.p.runs / rid / "run.json"
        try:
            self._check_live_record(rid, f)
        finally:
            self.ccx("stop", rid)
            child.communicate(timeout=30)
        # A live writer can make a backdated directory current again. Stop it
        # before exercising the fallback to the directory's own timestamp.
        self.p.ledger.unlink(missing_ok=True)
        stat = Path.stat

        def closed(path, *args, **kwargs):
            if path.parent == f.parent:
                raise PermissionError()
            return stat(path, *args, **kwargs)

        with self._refuse_record(f), mock.patch.object(Path, "stat", closed):
            self.assertEqual(self.left("dsh")[0], 0)
            was = f.parent.stat().st_mtime
            os.utime(f.parent, (time.time() - 86400 * 1.5,) * 2)
            self.assertAlmostEqual(self.left("dsh")[0], 1)
            os.utime(f.parent, (was, was))
        f.write_text("{", encoding="utf-8")
        self.assertEqual(self.left()[0], 0)
        r = self.ccx(*self.argv("dsh"))
        self.assertIn(f"the record of run {rid} cannot be read", r.stdout + r.stderr)
        self.assertNotIn("raise it", r.stdout + r.stderr)                            # a higher cap would not help
        for x in f.parent.iterdir():
            os.utime(x, (time.time() - 86400 * 1.5,) * 2)
        self.assertEqual(self.left(), (1, ""))                                       # not today's money

    def _refuse_record(self, f):
        look = ledger.look_record
        return mock.patch("ccx.ledger.look_record", side_effect=lambda x, *a: (None, ledger.REFUSED) if x == f else look(x, *a))

    def _check_live_record(self, rid, f):
        with self._refuse_record(f):
            for who in THREE:
                rest, why = self.left(who)
                self.assertEqual((rest, f"the record of run {rid} cannot be read" in why), (0, True), why)
            _, no = daymoney.take(self.p, self.cfg(), "dsh", {"run_id": "x", "attempts": []}, lambda: self.fail("it took a part"))
            self.assertEqual((no["cap"], no["spent"]), (no["day"]["daily_usd"], round(no["day"]["daily_usd"], 4)))
            self.assertEqual(self.left("claude"), (None, ""))
            self.assertEqual(no["day"]["unreadable"], [rid])
            hit = {**no, "stopped_before": "attempt"}
            self.assertNotIn("raise", livecap.go_on(hit))                            # nor is that said later
            self.assertNotIn("raise", workqueue._go_on({"id": "q1", "why": queue.STOPPED, "cap_hit": workqueue._cap_hit(hit)}))
            self.assertEqual(needsyou._used_up(hit), ["w_day_unreadable", {"runs": rid}])
        self.assertAlmostEqual(self.left("dsh")[0], 0.5)                             # it can be read again

    def test_a_run_at_work_holds_its_part_until_it_ends(self):
        self.cap(1)
        child, rid = self.start(*self.argv("deepseek", "--model", "deepseek-flash"), FAKE_STATUS="hang", FAKE_HANG_S="60")
        self.assertAlmostEqual(self.left("dsh")[0], 0.5)
        child2, second = self.start(*self.argv("dsh", "--max-usd", "9"), FAKE_STATUS="hang", FAKE_HANG_S="60")
        self.assertAlmostEqual(self.rec(second)["day_part"]["usd"], 0.5)
        rest, why = self.left("deepseek-codex")
        self.assertLessEqual(rest, 0)
        self.assertIn(rid, why)
        r = self.ccx(*self.argv("deepseek-codex", "--model", "deepseek-flash"))
        self.assertIn("held by", r.stdout + r.stderr)
        for one in (rid, second):
            self.ccx("stop", one)
        self.assertGreater(self.left()[0], 0.4)
        self.assertFalse([x for x in self.p.runs.iterdir() if (self.rec(x.name).get("day_part") or {}).get("held")
                          and self.rec(x.name)["state"] == "running"])

    @unittest.skipIf(os.name == "nt", "kill -9")
    def test_a_power_cut_gives_its_part_back(self):
        self.cap(1)
        child, rid = self.start(*self.argv("deepseek", "--model", "deepseek-flash"), **HANG)
        child.send_signal(signal.SIGKILL)
        os.killpg(self.rec(rid)["pid"], signal.SIGKILL)
        child.wait()
        end = time.monotonic() + 10
        while recover._at_work(self.rec(rid)) and time.monotonic() < end:
            time.sleep(0.05)
        rest = self.left()[0]
        self.assertEqual(self.rec(rid)["state"], "interrupted")
        self.assertGreater(self.rec(rid)["attempts"][0]["ae_usd"], 0)
        self.assertAlmostEqual(rest, 1 - self.rec(rid)["attempts"][0]["ae_usd"], places=5)
        self.assertAlmostEqual(self.left()[0], rest)

    @unittest.skipIf(os.name == "nt", "kill -9")
    def test_an_agent_that_outlives_its_ccx_may_spend_all_of_it(self):
        """Nobody reads what it costs from then on, also when it was given up with --abandon."""
        for abandon in (False, True):
            with self.subTest(abandon=abandon):
                self.fresh()
                self.cap(1)
                child, rid = self.start(*self.argv("deepseek", "--model", "deepseek-flash"), **HANG)
                agent = self.rec(rid)["pid"]
                if abandon:
                    self.ccx("stop", rid, "--abandon")
                else:
                    child.send_signal(signal.SIGKILL)
                    child.wait()
                try:
                    self.assertAlmostEqual(self.left()[0], 0.5)
                finally:
                    os.killpg(agent, signal.SIGKILL)
                child.wait()
                self.assertAlmostEqual(self.left()[0], 0.5)

    def test_killed_just_after_its_agent_ended(self):
        """The agent is gone from the record, what it cost is not there yet."""
        self.cap(1)
        rec = self.dead("dsh")
        rec["ccx_pid"], rec["ccx_start"] = rec["started_by"]["pid"], rec["started_by"]["start"]
        self.put(rec)
        with mock.patch.object(snapshots, "late") as late:                # what closes it owes it the second snapshot (#1971)
            self.assertAlmostEqual(self.left()[0], 0.5)
        self.assertNotEqual(self.rec(rec["run_id"])["state"], "running")
        late.assert_called_once_with(self.p, rec["run_id"])

    def test_a_dead_run_that_cannot_be_closed_counts_for_its_day_only(self):
        self.cap(1)
        rec = self.dead("dsh")
        rec["ccx_pid"], rec["ccx_start"] = rec["started_by"]["pid"], rec["started_by"]["start"]
        f = self.put(rec)
        with mock.patch.object(recover, "close_dead", side_effect=OSError("no")):
            self.assertAlmostEqual(self.left()[0], 0.5)
            old = ledger.midnight() - 5
            os.utime(f, (old, old))
            (f.parent / "beat").unlink(missing_ok=True)
            self.assertAlmostEqual(self.left()[0], 1)

    def test_one_another_ccx_is_closing_is_waited_for(self):
        self.cap(1)
        rec = self.dead("dsh")
        rec["ccx_pid"], rec["ccx_start"] = rec["started_by"]["pid"], rec["started_by"]["start"]
        f, asked = self.put(rec), []

        def closing(_dir):
            asked.append(1)
            if len(asked) == 3:                       # it is done
                rec.update(state="interrupted", attempts=[{"agent": "dsh", "ae_usd": 0.1}])
                rec["day_part"].update(held=False, till=time.time())
                self.put(rec)
            return True
        with mock.patch.object(recover, "close_dead"), mock.patch.object(recover, "being_closed", closing):
            self.assertAlmostEqual(self.left()[0], 0.9)
        self.assertTrue(f.exists())

    def test_given_up_while_it_waits_for_its_part(self):
        from ccx import oslock
        self.cap(1)
        self.p.state.mkdir(parents=True, exist_ok=True)
        before = len(self.calls())
        with oslock.hold(self.p.state / daymoney.LOCK, 5, "test"):
            child = subprocess.Popen([sys.executable, str(self.ccx_entrypoint), *self.argv("dsh")], cwd=self.work, env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
            self.addCleanup(lambda: (child.poll() is None and child.kill(), child.communicate()))
            end = time.monotonic() + 20
            while not (found := list(self.p.runs.glob("*/run.json")) if self.p.runs.exists() else []) and time.monotonic() < end:
                time.sleep(0.05)
            time.sleep(1)                             # past the look at the top of the loop
            self.ccx("stop", found[0].parent.name, "--abandon")
        child.wait(30)
        self.assertEqual(len(self.calls()), before)
        self.assertAlmostEqual(self.left()[0], 1)

    def test_an_odd_loss_does_not_keep_a_run_open(self):
        for odd in (0.5, "x", {}, None):
            rec = {"attempts": [], "day_part": {"with": ["dsh"], "usd": 1, "held": True, "lost": odd}}
            metering.day_settle(rec, 1.0, at_work=True)
            self.assertEqual((rec["day_part"]["held"], rec["day_part"]["lost"]), (False, [{"with": ["dsh"], "usd": 1.0}]))

    def test_an_odd_part_stops_nobody(self):
        self.cap(1)
        rec = self.rec(self.run_by("dsh")["run_id"])
        for odd in ([["a"]], "dsh", None, [{}]):
            self.fresh()
            rec["day_part"] = {"with": odd, "usd": 0.5, "held": True}
            self.put(rec)
            self.p.ledger.write_text(json.dumps({"run_id": "r", "ts": time.time(), "day_lost": [{"with": odd, "usd": 1}]}) + "\n",
                                     encoding="utf-8")
            self.assertGreater(self.left()[0], 0.9)

    def dead(self, who):
        """The record of a run whose ccx process is gone since it took its part."""
        rid = self.run_by(who)["run_id"]
        self.p.ledger.unlink()
        rec = self.rec(rid)
        for lock in (self.p.runs / rid).glob("final.lock*"):
            lock.unlink()
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        for k in ("ccx_pid", "ccx_start", "pid", "pid_start", "child", "host"):
            rec.pop(k, None)
        rec["started_by"].update(pid=gone.pid, start="1.0")
        rec.update(state="running", attempts=[], host=rec["started_by"]["host"], day_part={**rec["day_part"], "held": True},
                   current={"n": 0, "agent": who, "cli": who, "model": "deepseek-flash", "t0": time.time()})
        return rec

    def test_one_that_died_before_its_agent_started_holds_nothing(self):
        self.cap(1)
        rec = self.dead("dsh")
        del rec["host"]                                   # comes with the agent's number, as ccx_pid does
        self.put(rec)
        self.assertAlmostEqual(self.left()[0], 1)

    def test_many_at_once_never_hold_more_than_the_day(self):
        """Real processes that take at the same moment: each half of what the ones before it left, to the last one."""
        self.cap(1)
        code = ("import json, sys, time\nfrom pathlib import Path\nfrom ccx import daymoney, ledger\nfrom ccx.config import Paths, load_config\n"
                "import os, socket\nfrom ccx.runners import proc_start\n"
                "p, rid = Paths(Path(sys.argv[1])), sys.argv[2]\ncfg = load_config(p)\nd = p.runs / rid\nd.mkdir(parents=True)\n"
                "rec = {'run_id': rid, 'state': 'running', 'attempts': [], 'ccx_pid': os.getpid(), 'ccx_start': proc_start(os.getpid()),"
                " 'host': socket.gethostname()}\n"
                "while time.time() < float(sys.argv[3]): pass\n"
                "got, no = daymoney.take(p, cfg, sys.argv[4], rec, lambda: ledger.write_record(d, rec))\n"
                "print(json.dumps([got and got['cap'], no]), flush=True)\nsys.stdin.read()\n")
        at = str(time.time() + 4)
        day = time.strftime("%Y%m%d")
        kids = [subprocess.Popen([sys.executable, "-c", code, str(self.hub), f"{day}-000000-{n:04d}", at, THREE[n % 3]],
                                 cwd=Path(__file__).resolve().parent.parent, env=self.env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True) for n in range(8)]
        try:
            got = [json.loads(k.stdout.readline())[0] for k in kids]
            self.assertEqual(len(got), 8)
            for n, part in enumerate(sorted(got, reverse=True), 1):  # the order of the sum decides the sixth decimal (#1961)
                self.assertAlmostEqual(part, 0.5 ** n, places=5)
            self.assertAlmostEqual(self.left()[0], 1 - sum(got), places=5)
        finally:
            for k in kids:
                k.communicate("")
        self.assertAlmostEqual(self.left()[0], 1)                  # all of them gone: all of it back

    def test_the_lock_in_use_starts_nothing(self):
        self.cap(1)
        from ccx import oslock
        rec = {"run_id": "x", "attempts": []}
        with mock.patch.object(oslock, "hold", side_effect=oslock.Busy("today's spending is busy")):
            got, no = daymoney.take(self.p, self.cfg(), "dsh", rec, lambda: self.fail("written"))
        self.assertIsNone(got)
        self.assertIn("is busy", no["busy"])

    def test_no_daily_usd_no_part(self):
        self.assertEqual(daymoney.take(self.p, self.cfg(), "claude", {}, lambda: self.fail("written")), (None, None))
        self.assertNotIn("day_part", self.rec(self.run_by("claude")["run_id"]))


class TestConnection(Day):
    def test_the_cap_of_a_connection_is_not_one_the_job_was_given(self):
        from ccx import mcp_jobs
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        (self.work / "tasks").mkdir()
        jobs.where, jobs.checks, jobs._max_usd, jobs.program, jobs.actor = (self.work,), {}, 2.0, False, "x"
        for cap, there in ((2.0, True), (0.5, False)):        # the lower one was named by the person, on the command line
            with mock.patch.object(jobs, "_cap_for", return_value=cap), mock.patch.object(jobs, "_place", return_value=[]):
                self.assertEqual("--usual-cap" in jobs._argv({"task": "t", "to": "claude"}, "read", None), there)


class TestReviewer(Day):
    def test_a_review_takes_a_part_too(self):
        self.cap(1)
        with (self.hub / "ccx" / "tiers.toml").open("a", encoding="utf-8") as f:
            f.write('[review]\nby = { codex = "deepseek:deepseek-flash:high" }\n')
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init", "--allow-empty"], cwd=self.work, check=True)
        out = self.go("run", "--from", "user", "--to", "codex", "--mode", "write", "--force", "--new", "--review", "on", "write a.py",
                      FAKE_WRITE=f"{self.work / 'a.py'}=x = 1")
        [rev] = [self.rec(d.name) for d in self.p.runs.iterdir() if (self.rec(d.name).get("label") or "") == f"review:{out['run_id']}"]
        self.assertEqual(rev["day_part"]["usd"], 0.5)


if __name__ == "__main__":
    unittest.main()
