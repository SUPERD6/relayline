"""`[run] max_usd` holds every job, whichever command or connection starts it, and `[run] paid_daily_usd` what all agents
billed per token cost together in a day. Fake CLIs only."""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import cli, daymoney, jobcost, ledger, mcp_jobs, needsyou, queue as wq, receipt, ui  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import Paths, load_config  # noqa: E402
from ccx.request import Request  # noqa: E402
from test_one_account_day import HANG, Day  # noqa: E402
from test_queue_pipeline import QEnv  # noqa: E402

TINY = "0.0000001"
FAILS = f'"{sys.executable}" -c "raise SystemExit(1)"'
ELSE = f'"{sys.executable}" -c "import uuid; raise SystemExit(uuid.uuid4().hex)"'      # never the same error twice: that would end the piece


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
        return next(x for x in out["results"] if x["id"] == i)

    def set(self, usd):
        self.assertEqual(self.ccx("config", "set", "run.max_usd", usd).returncode, 0)

    def test_a_piece_at_its_cap_waits_for_the_person(self):
        self.set(TINY)
        i = self.add("--check", FAILS)
        self.q("run", "--from", "claude")
        it = self.item(i)
        self.assertEqual((it["status"], it["why"], it.get("failures")), ("blocked", "stopped", 0), it)
        self.assertIn("its spending cap is used up ($", it["cap_hit"]["said"])
        rec = {**ledger.load_run(self.p, it["run"]), "run_id": it["run"]}
        self.assertEqual(rec["kind"], "check_failed")                    # its receipt and its card name the queue's command, no other
        self.assertNotIn("ccx resume", hint := receipt.compact(rec)["hint"])
        self.assertIn(f"run --retry {i} --if-run {it['run']} --max-usd", hint)
        self.assertTrue(needsyou._act(rec, None, 0, None)["buttons"][-1]["cmd"].endswith(f"run --retry {i} --if-run {it['run']} --max-usd 0.51"))
        n = len(self.calls())
        self.q("run", "--from", "claude")                                # not by itself
        said = json.dumps(self.q("run", "--from", "claude", "--retry", i))      # nor by its name alone: nothing is left
        self.assertIn(f"`ccx q run --retry {i} --max-usd 0.51` goes on with it", said)
        self.assertEqual((len(self.calls()), self.item(i)["status"]), (n, "blocked"))
        self.q("run", "--from", "claude", "--retry", i, "--max-usd", "5")
        self.assertGreater(len(self.calls()), n)
        last = json.loads((self.p.runs / self.item(i)["run"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((last["max_usd_cap"], last["caps_given"]), (5, ["max_usd"]))
        self.assertAlmostEqual(last["max_usd_chain"][0], it["cost_usd"], places=5)
        self.assertEqual((self.item(i)["max_usd"], self.item(i).get("cap_hit")), (5, None))

    def test_the_pages_and_the_receipt_name_the_queues_command(self):
        rec = {"run_id": "r", "kind": "max_usd", "label": "q:q1", "parent_run": "q-1", "cwd": str(self.work), "to": "codex", "state": "finished", "tier": "T1", "mode": "read", "ok": False,
               "max_usd": {"cap": 1, "spent": 1.1, "stopped_before": "review"}, "attempts": [{"agent": "codex"}]}
        for day, more in ((None, " --max-usd N"), ({"with": ["dsh"], "daily_usd": 1}, "")):
            rec["max_usd"]["day"] = day
            got = [b["cmd"] for b in needsyou._asks(rec, None, 0, None)["buttons"]]
            self.assertTrue(got[-1].endswith(f"run --retry q1 --if-run r{more}"), got)
            self.assertIn("run --retry q1", receipt.compact(rec)["hint"])
        rec["attempts"] = []                                            # never started: still in its turn
        self.assertTrue(needsyou._asks(rec, None, 0, None)["buttons"][-1]["cmd"].endswith(" run"))
        rec.update(ok=True, kind="ok", attempts=[{"agent": "codex"}], result={"status": "done"})      # only its review did not run: the queue is done with it
        self.assertIn("`ccx resume r ", receipt.compact(rec)["hint"])
        rec["result"] = {"status": "blocked"}                           # it has a question: no piece the queue has stopped
        self.assertIn("`ccx resume r ", receipt.compact(rec)["hint"])
        rec["result"] = {"status": "failed"}                            # said by its agent: the queue has stopped the piece
        self.assertIn("run --retry q1", receipt.compact(rec)["hint"])

    def test_the_page_says_what_was_spent_and_what_goes_on(self):
        rec = {"run_id": "r", "kind": "max_usd", "to": "codex", "state": "finished", "mode": "read", "ok": False, "max_usd_cap": 10,
               "max_usd": {"cap": 10, "spent": 10.42, "stopped_before": "review"}, "attempts": [{"agent": "codex", "ae_usd": 10.42}]}
        act = needsyou._act(rec, None, 0, None)
        self.assertEqual((act["why"], act["buttons"][1]["usd"]), (["w_max_usd", {"used": "$10.42", "cap": "$10"}], "20.42"))
        rec.update(label="q:q1", parent_run="q-1")
        self.assertIn("ccx q run --retry q1 --if-run r --max-usd 20.42", needsyou._act(rec, None, 0, None)["buttons"][1]["cmd"])
        # Only a token amount can be reconstructed: never use that as the dollar suggestion.
        rec.update(max_tokens_cap=5000, attempts=[{"agent": "codex", "usage": {"input_tokens": 6000}}])
        self.assertIn("ccx q run --retry q1 --if-run r --max-usd N", needsyou._act(rec, None, 0, None)["buttons"][1]["cmd"])

    def test_a_piece_at_its_token_cap_resumes_the_run(self):
        rec = {"run_id": "r", "label": "q:q1", "parent_run": "q-1", "cwd": str(self.work),
               "to": "codex", "state": "finished", "tier": "T1", "mode": "read", "ok": False,
               "max_tokens_cap": 5000, "cap_chain": {"tokens": 4000},
               "max_usd": {"unit": "tokens", "cap": 5000, "spent": 6000, "stopped_before": "review"},
               "attempts": [{"agent": "codex", "usage": {"input_tokens": 2000}}]}
        for kind in ("max_usd", "check_failed"):
            rec.update(kind=kind, check={"cmd": "test", "passed": False, "exit": 1} if kind == "check_failed" else None)
            act = needsyou._act(rec, None, 0, None)
            self.assertEqual(act["why"][0], "w_q_tokens")
            button = act["buttons"][-1]
            it = {"id": "q1", "run": "r", "status": "blocked", "why": "stopped", **workqueue._capped(rec)}
            q = {"items": {"q1": it}, "order": ["q1"]}
            page = ui._queue_pieces(ui.Reader(self.p), self.work, q, {"r": rec}, {}, 0)[0]
            self.assertEqual(page["act"], act)
            self.assertFalse(button["run"])                       # still copy only
            for where, text in (("page", button["cmd"]), ("receipt", receipt.compact(rec)["hint"])):
                with self.subTest(kind=kind, where=where):
                    self.assertNotIn("ccx q run", text)
                    self.assertNotIn("--max-usd", text)
                    cmd = text.split("`")[1] if where == "receipt" else text
                    self.assertTrue(cmd.startswith("ccx resume r --max-tokens 11000"), cmd)
                    a = cli.parse(cmd.split()[1:])
                    self.assertEqual((a.run_id, a.max_tokens, a.brief_file), ("r", 11000, "FILE"))
                    if where == "receipt":
                        self.assertIn("q1 stays stopped", text)
                        self.assertIn("ccx q done q1 --ok 1", text)
                        self.assertIn("ccx q accept q1", text)

    def test_a_token_stop_in_a_run_names_the_follow_up_and_the_queue_separately(self):
        i = self.add()

        def at_limit(req, p):
            return {"run_id": req.run_id, "to": req.to, "mode": req.mode, "tier": "T1", "label": req.label,
                    "cwd": str(self.work), "state": "finished", "kind": "max_usd", "ok": False,
                    "max_usd": {"unit": "tokens", "cap": 5000, "spent": 6000, "stopped_before": "review"},
                    "attempts": [{"agent": "codex", "usage": {"input_tokens": 6000}}]}

        with mock.patch.dict(os.environ, self.env), mock.patch.object(workqueue, "run", at_limit):
            row = workqueue._one(self.item(i), self.work, "claude", self.p, load_config(self.p))
        saved = self.item(i)
        self.assertEqual((saved["status"], saved["why"]), ("blocked", "stopped"))
        self.assertIn(f"ccx resume {saved['run']} --max-tokens 11000 --brief-file FILE", row["next"])
        self.assertNotIn("--max-usd", row["next"])
        self.assertIn(f"ccx q done {i} --ok 1", row["next"])
        self.assertIn(f"ccx q accept {i}", row["next"])

    def test_token_stop_in_the_queue_list_and_page(self):
        hit = workqueue._cap_hit({"unit": "tokens", "cap": 5000, "spent": 6000})
        old = {"day": False, "said": "its spending cap is used up (6,000 tokens of 5,000 tokens)"}
        i = self.add()
        ledger.write_record(self.p.runs / "r", {"run_id": "r", "to": "claude"})        # the run it stopped in, which can go on
        for saved, amount in ((hit, "11000"), (old, "N")):
            wq.update(self.work, i, run="r", status="blocked", why="stopped", cap_hit=saved)
            q = wq.load(self.work)
            cmd = f"ccx resume r --max-tokens {amount} --brief-file FILE"
            with self.subTest(where="list", amount=amount):
                text = self.ccx("q", "ls").stdout
                self.assertNotIn("--max-usd", text)
                self.assertIn(f"`{cmd}`", text)
                self.assertIn(f"{i} stays stopped", text)
                self.assertIn(f"ccx q done {i} --ok 1", text)
                self.assertIn(f"ccx q accept {i}", text)
            with self.subTest(where="page", amount=amount):
                act = ui._queue_pieces(ui.Reader(self.p), self.work, q, {}, {}, 0)[0]["act"]
                button = act["buttons"][-1]
                self.assertEqual((button["cmd"], button["run"]), (cmd, False))
                self.assertEqual(act["why"][0], "w_q_tokens")
                self.assertEqual(self.item(i)["status"], "blocked")

    def test_the_parts_of_a_piece_share_its_cap(self):
        parts = json.dumps([{"title": "p1", "brief": "small one"}, {"title": "p2", "brief": "small two"}])
        for named, want in (("0.5", 0.25), ("0", 0), (TINY, wq.LEAST_CAP)):
            i = self.q("add", "one", "--brief", "look at BIG", "--to", "claude", "--mode", "read")["id"]
            out = self.ccx("q", "run", "--from", "codex", "--once", "--max-usd", named,
                           env={**self.env, "FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
            kids = self.one(json.loads(out.stdout), i)["split_into"]
            q = wq.load(self.work)
            for k in kids:
                self.assertAlmostEqual(wq.may_cost(q, q["items"][k], None), want, places=2 if want else 7, msg=named)
            n = len(list(self.p.runs.iterdir()))
            self.q("run", "--from", "codex")
            self.assertEqual([self.item(k)["status"] for k in kids], ["blocked" if named == TINY else "done"] * 2, named)
            self.assertEqual(len(list(self.p.runs.iterdir())) - n, 0 if named == TINY else 2)
        self.assertEqual(self.item(kids[0])["cap_hit"], {"said": f"the piece it was split from ({i}) has used up its spending cap",
                                                         "day": False, "usd": 0.5})

    def split(self, cap):
        """A piece that ran under `cap` and was split in two, which have not started."""
        parts = json.dumps([{"title": "p1", "brief": "small one"}, {"title": "p2", "brief": "small two"}])
        i = self.q("add", "one", "--brief", "look at BIG", "--to", "claude", "--mode", "read")["id"]
        out = self.ccx("q", "run", "--from", "codex", "--once", "--max-usd", cap,
                       env={**self.env, "FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        return self.one(json.loads(out.stdout), i)["split_into"]

    def ran_with(self, i):
        return ledger.load_run(self.p, self.item(i)["run"])["max_usd_cap"]

    def test_the_command_does_not_give_each_part_the_whole_cap(self):
        for cap, typed, want in (("0.5", "0.5", 0.25), ("0.5", "0", 0.25), ("0.5", "0.1", 0.05), ("0", "0.5", 0.25)):   # 0: no limit; one cap for both
            with self.subTest(cap=cap, typed=typed):
                kids = self.split(cap)
                self.q("run", "--from", "codex", "--max-usd", typed)
                for k in kids:
                    self.assertAlmostEqual(self.ran_with(k), want, places=2)
                    self.assertEqual((self.item(k)["cap_now"], self.item(k)["status"]), (self.ran_with(k), "done"))

    def test_the_command_gives_nothing_to_the_parts_of_a_piece_that_used_its_cap(self):
        kids = self.split(TINY)
        n = len(self.calls())
        self.q("run", "--from", "codex", "--max-usd", "0.5")
        self.assertEqual(([self.item(k)["status"] for k in kids], len(self.calls())), (["blocked"] * 2, n))
        self.assertIn("has used up its spending cap", self.item(kids[0])["cap_hit"]["said"])
        self.q("run", "--from", "codex", "--retry", kids[0], "--max-usd", "0.5")                # the part itself is named
        self.assertEqual((self.ran_with(kids[0]), self.item(kids[0])["status"], self.item(kids[1])["status"]), (0.5, "done", "blocked"))

    def test_a_piece_put_under_another_by_hand_is_no_part_of_it(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\nqueue_failure_limit = 9\n", encoding="utf-8")
        i = self.add("--check", ELSE)
        wq.update(self.work, i, parent="q0")                              # by hand, or of a piece that had no cap
        for typed in ("0.1", "0.5"):
            self.q("run", "--from", "claude", "--once", "--max-usd", typed)
            self.assertEqual((self.ran_with(i), self.item(i)["status"]), (float(typed), "todo"))

    def test_a_part_named_with_a_cap_has_that_one_from_then_on(self):
        kid = self.split(TINY)[0]
        self.q("run", "--from", "codex")
        self.q("run", "--from", "codex", "--retry", kid, "--max-usd", "2")
        q = wq.load(self.work)
        self.assertEqual([wq.shared_cap(q, q["items"][kid], None, x) for x in (None, 5, 1)], [2, 2, 1])

    def test_a_piece_split_while_the_command_runs(self):
        parts = json.dumps([{"title": "p1", "brief": "small one"}, {"title": "p2", "brief": "small two"}])
        i = self.q("add", "one", "--brief", "look at BIG", "--to", "claude", "--mode", "read")["id"]
        self.ccx("q", "run", "--from", "codex", "--max-usd", "0.5", env={**self.env, "FAKE_SPLIT_IF": "BIG", "FAKE_NEXT_STEP": parts})
        kids = [k for k, it in wq.load(self.work)["items"].items() if it.get("parent") == i]
        self.assertEqual(len(kids), 2)
        self.assertLessEqual(sum(map(self.ran_with, kids)) + self.item(i)["cost_usd"], 0.5)

    def test_a_cap_named_in_the_queue_holds_over_mcp(self):
        self.set("10")
        i = self.add()
        self.q("run", "--from", "claude", "--max-usd", "0.5")
        last = {**ledger.load_run(self.p, self.item(i)["run"]), "run_id": self.item(i)["run"]}
        jobs = mcp_jobs.Jobs.__new__(mcp_jobs.Jobs)
        jobs.p, jobs._max_usd, jobs._started_here = self.p, None, lambda rid: False
        self.assertEqual(jobs._cap_for(last), 0.5)

    def test_every_run_of_a_piece_counts(self):
        i = self.add("--check", ELSE)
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


class TestFinishedWorkIsKept(QEnv):
    """A follow-up that may not start any more takes nothing away from the work before it."""
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.assertEqual(self.ccx("config", "set", "run.max_usd", TINY).returncode, 0)

    def run_on(self, *argv, **env):
        return json.loads(self.ccx(*argv, env={**self.env, **env}).stdout)

    def test_way(self):
        out = self.run_on("way", "--risk", "visible", "--from", "claude", "--with", "codex,claude", "--cwd", str(self.work),
                          "change a.py", FAKE_REVIEW="issues")
        self.assertEqual(([s["step"] for s in out["steps"]], out["acceptance"]["verdict"]), (["plan", "build", "accept"], "issues"))
        self.assertEqual((out["state"], out["next"]), ("failed", f"ccx resume {out['run_id']} --max-usd 0.51 --brief-file FILE"))
        self.assertEqual(ledger.load_run(self.p, out["run_id"])["max_usd"]["stopped_before"], "fix round")

    def test_batch_merge(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"brief": f"look at {x}.py", "mode": "write", "minutes": 5, "to": "codex", "review": "off"}
                                              for x in "ab"]}), encoding="utf-8")
        out = self.run_on("batch", str(plan), "--merge", "--from", "claude")
        (merged,), rows = out["merged"], out["results"]
        self.assertEqual((merged["stopped"], merged["fix_run"]), ("max_usd", None))
        for x in rows:
            self.assertEqual((x["merged_run"], x["kind"]), (merged["run_id"], "max_usd"))
            self.assertIn(f"ccx resume {merged['run_id']} --max-usd 0.51", x["hint"])


class TestQueueDay(Day):
    def setUp(self):
        super().setUp()
        # One budget day for every command of a test, also when the host crosses midnight meanwhile: the commands run near
        # local noon (POSIX TZ counts hours west of UTC). The ledger's times and this process's clock stay as they are (#2223).
        self.env["TZ"] = f"UTC{time.gmtime().tm_hour - 12:+d}"
        self.cap(100)

    def q(self, *argv, **env):
        return self.go("q", *argv, **env)

    def add(self, name):
        return self.q("add", name, "--brief", f"look at a.py {name}", "--to", "deepseek", "--mode", "read")["id"]

    def item(self, i):
        return wq.load(self.work)["items"][i]

    def total(self, usd):
        self.assertEqual(self.ccx("config", "set", "run.paid_daily_usd", usd).returncode, 0)

    def test_a_used_up_day_is_no_failure_of_a_piece(self):
        self.total("0.0001")
        i = self.add("one")
        self.q("run", "--from", "claude", **HANG)
        stopped = self.item(i)
        self.assertEqual((stopped["status"], stopped["why"], stopped["cap_hit"]["day"]), ("blocked", "stopped", True))
        self.q("run", "--from", "claude", "--retry", i)                                  # nothing is left today
        self.assertEqual({k: self.item(i).get(k) for k in ("status", "why", "cap_hit", "run")},
                         {k: stopped.get(k) for k in ("status", "why", "cap_hit", "run")})
        two = self.add("two")
        for _ in range(4):
            row = self.q("run", "--from", "claude")["results"][0]
            self.assertIn("run.paid_daily_usd = 0.0001", row["skipped"])
        self.assertEqual((self.item(two)["status"], self.item(two).get("failures") or 0), ("todo", 0))
        wq.update(self.work, two, status="failed", failures=3)
        row = self.q("run", "--from", "claude", "--retry", two, "--force", "--reason", "again")["results"][0]
        self.assertEqual((row["status"], row["skipped"].endswith("Retry it again then")), ("failed", True), row)
        wq.update(self.work, two, status="todo", failures=0)
        self.total("50")
        self.q("run", "--from", "claude")
        self.assertEqual(self.item(two)["status"], "done")

    def test_a_batch_still_gives_the_receipts_of_the_others(self):
        self.total("0.0001")
        self.add("one")
        self.q("run", "--from", "claude", **HANG)                                         # the day's money is gone
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"brief": f"look at {to}.py", "mode": "read", "minutes": 5, "to": to, "review": "off", "again": True}
                                              for to in ("codex", "deepseek", "codex")]}), encoding="utf-8")
        rows = self.go("batch", str(plan), "--from", "claude")["results"]
        self.assertEqual([x["ok"] for x in rows], [True, False, True], rows)
        self.assertIn("run.paid_daily_usd = 0.0001", rows[1]["skipped"])

    def test_a_cap_for_every_piece_leaves_room_for_the_next(self):
        self.total("2")
        both = [self.add("one"), self.add("two")]
        self.q("run", "--from", "claude", "--max", "2", "--max-usd", "5", FAKE_STATUS="hang", FAKE_HANG_S="3")
        self.assertEqual([self.item(i)["status"] for i in both], ["done", "done"])
        parts = [self.rec(self.item(i)["run"])["day_part"]["usd"] for i in both]
        self.assertLessEqual(max(parts), 1)


class TestAccounts(Day):
    """What may be taken is a round number here: a cap keeps a quarter back. An agent whose account's own `daily_usd` is above the total, beside one that has less."""
    CFG = {"providers": {"a": {"agent": "claude", "env": {"ANTHROPIC_API_KEY": "$A"}, "daily_usd": 1 / 0.75},
                         "c": {"agent": "claude", "env": {"ANTHROPIC_API_KEY": "$C"}, "daily_usd": 9.0}}, "run": {"paid_daily_usd": 2 / 0.75}}

    def begin(self, n):
        from time import strftime, time
        rec = {"run_id": strftime("%Y%m%d-%H%M%S-") + n, "state": "running", "ts": time(), "attempts": [], "to": "c"}
        (self.p.runs / rec["run_id"]).mkdir(parents=True)
        self.put(rec)
        return rec

    def take(self, who, rec, **kw):
        with mock.patch("ccx.daymoney._died", return_value=False):
            return daymoney.take(self.p, self.CFG, who, rec, lambda: self.put(rec), **kw)[0]

    def rest(self, who):
        with mock.patch("ccx.daymoney._died", return_value=False):
            return round(daymoney.left(self.p, self.CFG, who)[0], 4)

    def ended(self, rec, who, usd):
        rec["attempts"].append({"agent": who, "ok": usd is not None, "kind": "ok" if usd else "error", "ae_usd": usd,
                                "usage": {"input_tokens": 5, "output_tokens": 5}})
        daymoney.give(rec)
        self.put(rec)

    def setUp(self):
        super().setUp()
        self.p.state.mkdir(parents=True, exist_ok=True)

    def test_its_part_is_only_its_own_accounts(self):
        rec = self.begin("0001")
        self.assertEqual(self.take("c", rec)["cap"], 1)
        self.assertEqual(self.rest("a"), 1)
        self.ended(rec, "c", None)                                       # all it was given counts, for c and the total
        self.assertEqual((self.rest("a"), self.rest("c")), (1, 1))

    def test_a_run_that_changes_accounts_keeps_the_total(self):
        rec = self.begin("0001")
        self.take("c", rec)
        self.ended(rec, "c", 0.95)
        first = self.take("a", rec)["cap"]
        second = self.take("c", self.begin("0002"), most=2, named=True)["cap"]
        self.assertAlmostEqual(0.95 + first + second, 2)

    def test_an_unknown_cost_stays_with_the_account_it_was_of(self):
        rec = self.begin("0001")
        self.take("c", rec)
        self.ended(rec, "c", None)
        self.take("a", rec)
        self.ended(rec, "a", 0.01)
        self.assertEqual(self.rest("a"), 0.99)
        cfg = {**self.CFG, "providers": {**self.CFG["providers"], "c": {**self.CFG["providers"]["c"], "daily_usd": 1 / 0.75}}}
        for closed in (False, True):                                     # read from its record, then from its ledger row
            if closed:
                ledger.append(self.p, {**rec, "state": "finished"})
            with mock.patch("ccx.daymoney._died", return_value=False):
                self.assertEqual([round(daymoney.left(self.p, cfg, x)[0], 4) for x in "ac"], [0.99, 0])


class TestTotal(Day):
    def total(self, usd):
        f = self.hub / "ccx" / "tiers.toml"
        f.write_text(f.read_text(encoding="utf-8") + f"[providers.glm]\ndaily_usd = 1\n[run]\npaid_daily_usd = {usd}\n", encoding="utf-8")
        self.env["ZAI_API_KEY"] = "k"

    def test_two_accounts_share_the_total(self):
        self.cap(1)
        self.total(1.6)                                                   # of which 1.2 may be taken
        self.assertAlmostEqual(self.left()[0], 1)                         # its own is less
        rec = self.rec(self.run_by("dsh", "--max-usd", "0.9")["run_id"])
        cost = rec["attempts"][0]["ae_usd"]
        for who, want in (("deepseek", 1 - cost), ("glm", min(0.75, 1.2 - cost))):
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

    def test_without_a_cap_of_its_own_the_usual_one_and_the_total_hold(self):
        cfg = {"providers": {"x": {"agent": "claude", "env": {}}}, "run": {"paid_daily_usd": 2}}
        self.assertEqual([x[0] for x in daymoney.limits(cfg, "x")], [1.0, 2.0])
        self.assertEqual([x[0] for x in daymoney.limits({**cfg, "run": {"paid_daily_usd": 0}}, "x")], [1.0])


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
