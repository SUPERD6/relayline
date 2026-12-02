"""#817: a resumed Claude session reports the WHOLE session's `modelUsage` / `total_cost_usd`; ccx took each as the
attempt's own and added them up. Now it reads the session's last `cost-state` line before the attempt and subtracts it.
Hand-built event streams and session files only; no real CLI is run, nothing is paid.

Numbers (the #817 review's three-link chain, a real one): running output totals 1,145 / 1,823 / 2,594, so each
link's own output is 1,145 / 678 / 771; running cost $0.00295 / $0.00375 / $0.00462, so each link's own is
$0.00295 / $0.00080 / $0.00087.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import learn, reqstats  # noqa: E402
from ccx.agents.claude import claude_growth as _growth, parse_claude  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import FAKES, Env  # noqa: E402

KEYS = ("input_tokens", "cache_write_tokens", "cache_write_1h_tokens", "cached_input_tokens", "output_tokens")


def u(fresh=0, write=0, w1h=None, cached=0, out=0):
    return {"input_tokens": fresh, "cache_write_tokens": write,
            "cache_write_1h_tokens": write if w1h is None else w1h, "cached_input_tokens": cached,
            "output_tokens": out}


def claude_growth(usage, cost, prior, last=None):
    """claude_growth with a last request that fits any total used below (zeros: nothing to hold)."""
    return _growth(usage, cost, prior, u() if last is None else last)


def cost_state(sid, cost, **models):
    return {"type": "cost-state", "sessionId": sid, "totalCostUSD": cost, "modelUsage": {
        m: {"inputTokens": v[0], "outputTokens": v[3], "cacheReadInputTokens": v[2], "cacheCreationInputTokens": v[1],
            "cacheCreationEphemeral1hInputTokens": v[1]} for m, v in models.items()}}


class TestSessionTotal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "claude"
        self.cwd = Path(self.tmp.name) / "proj"
        self.cwd.mkdir()
        import re
        self.dir = self.home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.cwd.resolve()))
        self.dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, sid, *lines):
        text = "".join((l if isinstance(l, str) else json.dumps(l)) + "\n" for l in lines)
        (self.dir / f"{sid}.jsonl").write_text(text, encoding="utf-8", newline="")

    def total(self, sid="s1", cwd=True):
        return reqstats.session_total(sid, self.cwd if cwd else None, self.home)

    def test_the_last_cost_state_line_wins(self):
        self.put("s1", cost_state("s1", 0.1, m=(1, 2, 3, 4)), {"type": "assistant"},
                 cost_state("s1", 0.3, m=(10, 20, 30, 40)), {"type": "user"})
        self.assertEqual(self.total(), {"usage": u(10, 20, cached=30, out=40), "cost_usd": 0.3})

    def test_models_are_summed(self):
        self.put("s1", cost_state("s1", 0.5, a=(1, 2, 3, 4), b=(10, 20, 30, 40)))
        self.assertEqual(self.total()["usage"], u(11, 22, cached=33, out=44))

    def test_found_by_session_id_when_the_folder_is_not_known(self):
        self.put("s1", cost_state("s1", 0.5, a=(1, 2, 3, 4)))
        self.assertEqual(self.total(cwd=False)["cost_usd"], 0.5)

    def test_everything_missing_or_odd_gives_none(self):
        self.assertIsNone(self.total())                                            # no file
        self.put("s1", {"type": "user"}, {"type": "assistant"})
        self.assertIsNone(self.total())                                            # no cost-state line
        self.put("s1", cost_state("s1", 0.1, m=(1, 2, 3, 4)), '{"type": "cost-state", "totalCostUSD": ')
        self.assertIsNone(self.total())                                            # the last one is broken: no older
        self.put("s1", {"type": "cost-state", "totalCostUSD": "0.1", "modelUsage": {"m": {}}})
        self.assertIsNone(self.total())                                            # cost not a number
        self.put("s1", {"type": "cost-state", "totalCostUSD": True, "modelUsage": {"m": {}}})
        self.assertIsNone(self.total())
        self.put("s1", {"type": "cost-state", "totalCostUSD": 0.1, "modelUsage": {}})
        self.assertIsNone(self.total())                                            # no models
        self.put("s1", {"type": "cost-state", "totalCostUSD": 0.1, "modelUsage": {"m": {"inputTokens": "5"}}})
        self.assertIsNone(self.total())                                            # a count that is not a number
        self.put("s1", {"type": "other", "note": '"cost-state"'})
        self.assertIsNone(self.total())                                            # the marker in another line
        self.assertIsNone(self.total(sid=""))
        self.assertIsNone(self.total(sid=None))
        (self.dir / "dir.jsonl").mkdir()
        self.assertIsNone(self.total("dir"))                                       # a folder, not a file

    def test_a_big_file_is_read_from_its_end(self):
        pad = "x" * 1000
        self.put("s1", cost_state("s1", 0.1, m=(1, 2, 3, 4)), *[{"type": "user", "t": pad}] * 3000,
                 cost_state("s1", 0.7, m=(7, 7, 7, 7)), *[{"type": "user", "t": pad}] * 2500)    # ~5.5 MB, > 1 block
        self.assertEqual(self.total()["cost_usd"], 0.7)

    def test_a_line_beyond_the_scan_limit_is_not_found(self):
        pad = "x" * 1000
        self.put("s1", cost_state("s1", 0.1, m=(1, 2, 3, 4)), *[{"type": "user", "t": pad}] * 100)
        f = self.dir / "s1.jsonl"
        self.assertIsNone(reqstats._last_line_with(f, b'"cost-state"', limit=50_000))
        self.assertIsNotNone(reqstats._last_line_with(f, b'"cost-state"', limit=10_000_000))

    def test_an_unreadable_file_gives_none(self):
        self.put("s1", cost_state("s1", 0.1, m=(1, 2, 3, 4)))
        from unittest import mock
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertIsNone(self.total())


class TestClaudeGrowth(unittest.TestCase):
    def prior(self, **kw):
        return {"usage": u(10, 1000, cached=2000, out=100), "cost_usd": 0.01, **kw}

    def test_the_difference_is_the_attempts_own_part(self):
        got = claude_growth(u(25, 1600, cached=5000, out=350), 0.034, self.prior())
        self.assertEqual(got[0], u(15, 600, cached=3000, out=250))
        self.assertAlmostEqual(got[1], 0.024, places=9)

    def test_a_zero_difference_is_zero_not_a_fallback(self):
        got = claude_growth(u(10, 1000, cached=2000, out=100), 0.01, self.prior())
        self.assertEqual(got[0], u())
        self.assertEqual(got[1], 0.0)

    def test_any_field_smaller_keeps_the_reported_numbers(self):
        for key in ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens"):
            usage = u(25, 1600, cached=5000, out=350)
            usage[key] = self.prior()["usage"][key] - 1
            self.assertIsNone(claude_growth(usage, 0.034, self.prior()), key)

    def test_cost_smaller_keeps_the_reported_numbers(self):
        self.assertIsNone(claude_growth(u(25, 1600, cached=5000, out=350), 0.009, self.prior()))

    def test_missing_or_odd_inputs_keep_the_reported_numbers(self):
        good = u(25, 1600, cached=5000, out=350)
        self.assertIsNone(claude_growth(good, 0.03, None))
        self.assertIsNone(claude_growth({}, 0.03, self.prior()))
        self.assertIsNone(claude_growth(good, 0.03, {"cost_usd": 0.01}))
        self.assertIsNone(claude_growth(good, 0.03, {"usage": u(1), "cost_usd": None}))
        self.assertIsNone(claude_growth(good, "0.03", self.prior()))
        self.assertIsNone(claude_growth(good, True, self.prior()))
        self.assertIsNone(claude_growth({**good, "output_tokens": -5}, 0.03, self.prior()))
        self.assertIsNone(claude_growth({k: v for k, v in good.items() if k != "output_tokens"}, 0.03, self.prior()))

    def test_no_reported_cost_still_subtracts_tokens(self):
        got = claude_growth(u(25, 1600, cached=5000, out=350), None, self.prior())
        self.assertEqual(got[0]["output_tokens"], 250)
        self.assertIsNone(got[1])

    def test_one_hour_writes(self):
        # all writes 1-hour (parse_claude's reading): the difference is 1-hour too
        self.assertEqual(claude_growth(u(25, 1600, cached=2000, out=100), 0.03, self.prior())[0]["cache_write_1h_tokens"], 600)
        # a part of the writes 5-minute: the 1-hour part never exceeds the difference
        got = claude_growth(u(25, 1600, w1h=300, cached=2000, out=100), 0.03, self.prior())[0]
        self.assertEqual((got["cache_write_tokens"], got["cache_write_1h_tokens"]), (600, 300))
        got = claude_growth(u(25, 1600, w1h=900, cached=2000, out=100), 0.03, self.prior())[0]
        self.assertEqual(got["cache_write_1h_tokens"], 600)

    def test_without_the_last_request_nothing_is_subtracted(self):
        # Outcome.cumulative_from is None when `usage` did not come from modelUsage (a round alone may be all it is)
        self.assertIsNone(_growth(u(25, 1600, cached=5000, out=350), 0.034, self.prior(), None))
        self.assertIsNone(_growth(u(25, 1600, cached=5000, out=350), 0.034, self.prior(), {}))

    def test_a_total_that_cannot_hold_earlier_plus_last_is_not_subtracted(self):
        # the review's example: earlier total 800 output, this round alone 900, reported 900 (a round, not a total)
        prior = {"usage": u(out=800), "cost_usd": 0.01}
        self.assertIsNone(_growth(u(out=900), 0.02, prior, u(out=900)))              # 900 < 800 + 900
        self.assertEqual(_growth(u(out=1700), 0.02, prior, u(out=900))[0]["output_tokens"], 900)     # a real total
        for key in ("input_tokens", "cache_write_tokens", "cached_input_tokens"):
            usage, last = u(25, 1600, cached=5000, out=350), u()
            last[key] = usage[key] - self.prior()["usage"][key] + 1                 # one more than the growth
            self.assertIsNone(_growth(usage, 0.034, self.prior(), last), key)

    def test_parse_claude_marks_a_total_taken_from_model_usage(self):
        res = {"type": "result", "is_error": False, "session_id": "s", "structured_output": {"status": "done"},
               "usage": {"input_tokens": 3, "output_tokens": 678}}
        self.assertIsNone(parse_claude(json.dumps(res), "", 0).cumulative_from)        # no modelUsage: not a total
        res["modelUsage"] = {"claude-haiku-5-5": {"inputTokens": 30, "outputTokens": 1823}}
        oc = parse_claude(json.dumps(res), "", 0)
        self.assertEqual((oc.usage["output_tokens"], oc.cumulative_from["output_tokens"]), (1823, 678))
        res["modelUsage"] = {"claude-haiku-5-5": {"inputTokens": 1, "outputTokens": 5}}   # smaller than usage: not used
        self.assertIsNone(parse_claude(json.dumps(res), "", 0).cumulative_from)

    def test_parse_claude_numbers_are_unchanged(self):
        # a stream with a result whose usage is the last request and modelUsage the session: parse_claude is as before
        res = {"type": "result", "is_error": False, "session_id": "s", "structured_output": {"status": "done"},
               "total_cost_usd": 0.00375, "usage": {"input_tokens": 3, "output_tokens": 678},
               "modelUsage": {"claude-haiku-5-5": {"inputTokens": 30, "outputTokens": 1823, "cacheReadInputTokens": 0,
                                                   "cacheCreationInputTokens": 0}}}
        oc = parse_claude(json.dumps(res), "", 0)
        self.assertEqual(oc.usage["output_tokens"], 1823)
        self.assertEqual(oc.cost_usd, 0.00375)


CHAIN_OUT = (1145, 678, 771)                     # each link's own output (running: 1,145 / 1,823 / 2,594)
CHAIN_COST = (0.00295, 0.0008, 0.00087)          # each link's own cost (running: 0.00295 / 0.00375 / 0.00462)
STEPS = [{"fresh": 10, "write": 1000, "read": 2000, "out": o, "cost": c} for o, c in zip(CHAIN_OUT, CHAIN_COST)]
CUM_CLAUDE = FAKES / "fake_claude_cum.py"


class Cum(Env):
    def go(self, *extra, steps=None, env=None, seat="s", args=()):
        e = {"CCX_CLAUDE_BIN": str(CUM_CLAUDE), "FAKE_CUM_STATE": str(self.hub.parent / "cum-state.json"),
             "FAKE_CUM_STEPS": json.dumps(steps or STEPS), **(env or {})}
        r = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--review", "off", "--no-fallback",
                     "--seat", seat, *args, *extra, "do the thing", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(
            encoding="utf-8"))

    def price(self, rec, usage):
        a = rec["attempts"][0]
        return learn.price_usd(Paths(self.hub), "claude", a["model"], usage, ts=a.get("t0"))


class TestResumedChain(Cum):
    def test_three_links_each_count_only_their_own(self):
        recs = [self.go(), self.go(), self.go()]
        self.assertEqual(len({r["attempts"][0]["session_id"] for r in recs}), 1)        # one session, resumed twice
        for rec, out, cost in zip(recs, CHAIN_OUT, CHAIN_COST):
            a = rec["attempts"][0]
            self.assertEqual(a["usage"], u(10, 1000, cached=2000, out=out))
            self.assertAlmostEqual(a["cost_usd"], cost, places=8)
            own = self.price(rec, a["usage"])
            self.assertAlmostEqual(a["ae_usd"], own, places=6)
        # the ledger adds the links up: the sum is the last running total, counted once
        self.assertEqual(sum(r["attempts"][0]["usage"]["output_tokens"] for r in recs), 2594)
        self.assertAlmostEqual(sum(r["attempts"][0]["cost_usd"] for r in recs), 0.00462, places=8)

    def test_a_retry_inside_one_run_counts_each_attempt_once(self):
        steps = [{"fresh": 10, "write": 1000, "read": 2000, "out": 500, "cost": 0.002},
                 {"fresh": 12, "write": 300, "read": 3000, "out": 200, "cost": 0.001}]
        rec = self.go(steps=steps, env={"FAKE_CUM_BLOCK_FIRST": "1"})
        atts = rec["attempts"]
        self.assertEqual(len(atts), 2, [a["kind"] for a in atts])
        self.assertEqual(atts[0]["session_id"], atts[1]["session_id"])
        self.assertEqual([a["usage"]["output_tokens"] for a in atts], [500, 200])
        self.assertEqual([a["usage"]["cache_write_tokens"] for a in atts], [1000, 300])
        self.assertAlmostEqual(atts[1]["cost_usd"], 0.001, places=8)
        # --max-usd and the receipt add the attempts: that sum is the session's one running total, not 1x + 2x
        from ccx import delegate
        self.assertAlmostEqual(sum(a["cost_usd"] for a in atts), 0.003, places=8)
        priced = sum(learn.price_usd(Paths(self.hub), "claude", a["model"], a["usage"], ts=a.get("t0")) for a in atts)
        self.assertAlmostEqual(delegate._spent(rec), priced, places=6)

    def test_a_first_attempt_is_untouched(self):
        a = self.go()["attempts"][0]
        self.assertEqual(a["usage"]["output_tokens"], 1145)

    def test_a_report_without_model_usage_is_not_subtracted(self):
        # the review's example: earlier total 800 output, then a round of 900 reported alone (no modelUsage)
        steps = [{"fresh": 10, "write": 1000, "read": 2000, "out": 800, "cost": 0.002},
                 {"fresh": 10, "write": 1000, "read": 2000, "out": 900, "cost": 0.002}]
        self.go(steps=steps)
        a = self.go(steps=steps, env={"FAKE_CUM_NO_MODELUSAGE": "1"})["attempts"][0]
        self.assertEqual(a["usage"]["output_tokens"], 900)                          # not 900 - 800 = 100


class TestFallsBackToTheReportedNumbers(Cum):
    def cumulative(self, **env):
        self.go(env=env)                                    # link 1 (it writes, or not, its cost-state line)
        a = self.go(env=env)["attempts"][0]                  # link 2: the prior total is not readable
        return a

    def check_same_as_today(self, a):
        self.assertEqual(a["usage"]["output_tokens"], 1823)                 # the running total, as before the fix
        self.assertAlmostEqual(a["cost_usd"], 0.00375, places=8)

    def test_no_cost_state_line(self):
        self.check_same_as_today(self.cumulative(FAKE_CUM_STATE_LINE="skip"))

    def test_broken_cost_state_line(self):
        self.check_same_as_today(self.cumulative(FAKE_CUM_STATE_LINE="garbage"))

    def test_changed_format(self):
        self.check_same_as_today(self.cumulative(FAKE_CUM_STATE_LINE=json.dumps(
            {"type": "cost-state", "cost": {"usd": 0.003}, "tokens": {"out": 1145}})))

    def test_running_total_that_went_backwards(self):
        # the file says link 1 had 5,000 output tokens and $1: more than link 2 reports -> not subtracted
        a = self.cumulative(FAKE_CUM_STATE_LINE=json.dumps(cost_state("x", 1.0, m=(10, 1000, 2000, 5000))))
        self.check_same_as_today(a)

    def test_session_file_gone(self):
        self.go()
        for f in (self.home_claude / "projects").rglob("*.jsonl"):
            f.unlink()
        self.check_same_as_today(self.go()["attempts"][0])


class TestOthersUnchanged(Cum):
    def test_a_fresh_claude_session_and_codex_are_as_before(self):
        rec = self.go(seat="fresh-a")                       # a new seat: nothing to resume
        self.assertEqual(rec["attempts"][0]["usage"]["output_tokens"], 1145)
        out = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--new", "--review", "off", "x")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        run = json.loads(out.stdout)["run_id"]
        a = json.loads((self.hub / "ccx" / "runs" / run / "run.json").read_text(encoding="utf-8"))["attempts"][0]
        self.assertEqual(a["usage"], {"input_tokens": 400, "cache_write_tokens": 0, "cache_write_1h_tokens": 0,
                                      "cached_input_tokens": 800, "output_tokens": 150})
        self.assertIsNone(a["cost_usd"])

    def test_provider_run_through_the_claude_cli_counts_only_its_own_part(self):
        env = {"CCX_CLAUDE_BIN": str(CUM_CLAUDE), "FAKE_CUM_STATE": str(self.hub.parent / "cum.json"),
               "FAKE_CUM_STEPS": json.dumps(STEPS), "ZAI_API_KEY": "zk"}
        recs = []
        for _ in range(2):
            r = self.ccx("run", "--from", "codex", "--provider", "glm", "--review", "off", "--no-fallback",
                         "--seat", "p", "x", env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            recs.append(json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(
                encoding="utf-8")))
        self.assertEqual([r["attempts"][0]["usage"]["output_tokens"] for r in recs], [1145, 678])
        self.assertIsNone(recs[1]["attempts"][0]["cost_usd"])           # a provider keeps it empty, as before

    def test_a_forked_session_is_not_subtracted(self):
        first = self.go(seat="lead")                     # a session with a readable total: the "lead"
        lead = first["attempts"][0]["session_id"]
        e = {"CCX_CLAUDE_BIN": str(CUM_CLAUDE), "FAKE_CUM_STATE": str(self.hub.parent / "cum-state.json"),
             "FAKE_CUM_STEPS": json.dumps(STEPS), "CLAUDE_CODE_SESSION_ID": lead}
        r = self.ccx("run", "--from", "claude", "--to", "claude", "--tier", "T2", "--review", "off", "--no-fallback",
                     "--fork", "x", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(
            encoding="utf-8"))
        # the fake resumes `lead` and reports its running total (1,145 + 678): left as reported, as before the fix
        self.assertEqual(rec["attempts"][0]["usage"]["output_tokens"], 1823)


if __name__ == "__main__":
    unittest.main()
