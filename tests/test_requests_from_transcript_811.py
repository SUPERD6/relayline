"""#811: a Haiku request over the long-prompt threshold is priced 5x (#790), request by request. The per-request
numbers came from the stream-json, where an assistant message's `output_tokens` is a placeholder (4, not the final
count), so a long request's output surcharge was nearly all missed. They now come from the attempt's window of the
session transcript (final numbers), with a check against the attempt's own totals. Hand-built streams and
transcripts only; no real CLI is run, nothing is paid.

The #811 review's first stream, as an example (Haiku 5.5, $/MTok: input 0.10, 1h cache write 0.20, read 0.01,
output 0.50, a request over 100,000 prompt tokens pays 5x on every line). Two requests, 65,852 output tokens in all:
  R1: 1,000 fresh + 20,000 write(1h), prompt 21,000, out 1,500
  R2:   500 fresh + 119,500 read,     prompt 120,000 (long), out 64,352
  flat price of the attempt: 150 + 4,000 + 1,195 + 32,926 = 38,271 -> $0.038271
  R2's own flat price with its real output: 50 + 1,195 + 32,176 = 33,421; the 4x surcharge: 133,684
  -> with the transcript's outputs: $0.171955
  -> with the stream's placeholders (R2 out 4): R2 flat 1,247, surcharge 4,988 -> $0.043259, the old estimate (-75%)
"""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import delegate, learn, reqstats  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import FAKES, Env  # noqa: E402
from test_long_prompt_paths_794 import HAIKU, _slug, iso, msg  # noqa: E402

TX = FAKES / "fake_claude_tx.py"
T0 = 1_800_000_000.0
SID = "sess-811"
R1 = {"id": "m1", "fresh": 1000, "write": 20000, "read": 0, "out": 1500}
R2 = {"id": "m2", "fresh": 500, "write": 0, "read": 119500, "out": 64352}
HAND_TRANSCRIPT = 0.171955
HAND_STREAM = 0.043259


def u(fresh=0, write=0, cached=0, out=0):
    return {"input_tokens": fresh, "cache_write_tokens": write, "cache_write_1h_tokens": write,
            "cached_input_tokens": cached, "output_tokens": out}


def total(*rs):
    return u(sum(r["fresh"] for r in rs), sum(r["write"] for r in rs), sum(r["read"] for r in rs),
             sum(r["out"] for r in rs))


def row(mid, fresh, write, read, out, ts, model=HAIKU):
    return json.dumps(msg(mid, model, fresh, write, read, out, SID, ts))


def stream(*rs, out=4):
    return "\n".join(json.dumps({"type": "assistant", "session_id": SID, "message": {
        "id": r["id"], "model": HAIKU, "usage": {
            "input_tokens": r["fresh"], "cache_creation_input_tokens": r["write"], "cache_read_input_tokens": r["read"],
            "output_tokens": out, "cache_creation": {"ephemeral_1h_input_tokens": r["write"]}}}}) for r in rs)


class Base(Env):
    def price(self, usage, requests=None, model="claude-haiku-5-5"):
        return learn.price_usd(Paths(self.hub), "claude", model, usage, requests=requests)


class TestPricedRequests(Base):
    def put(self, rows, sid=SID):
        proj = self.home_claude / "projects" / _slug(self.work)
        proj.mkdir(parents=True, exist_ok=True)
        (proj / f"{sid}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")

    def get(self, so, base, since=T0):
        with mock.patch.dict(os.environ, self.env):
            return reqstats.priced_requests(so, SID, self.work, since, base)

    def test_the_transcripts_final_outputs_are_used_and_the_example_is_priced(self):
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1), row("m2", 500, 0, 119500, 64352, T0 + 2)])
        base = total(R1, R2)
        got = self.get(stream(R1, R2), base)
        self.assertEqual([r["output_tokens"] for r in got], [1500, 64352])
        self.assertAlmostEqual(self.price(base, got), HAND_TRANSCRIPT, places=6)
        old = reqstats.claude_request_usages(stream(R1, R2).splitlines())
        self.assertEqual([r["output_tokens"] for r in old], [4, 4])
        self.assertAlmostEqual(self.price(base, old), HAND_STREAM, places=6)       # what main priced: 75% lower

    def test_an_early_row_of_the_same_message_does_not_count(self):
        self.put([row("m1", 1000, 20000, 0, 4, T0 + 1), row("m1", 1000, 20000, 0, 1500, T0 + 3),
                  row("m2", 500, 0, 119500, 64352, T0 + 4)])
        self.assertEqual([r["output_tokens"] for r in self.get(stream(R1, R2), total(R1, R2))], [1500, 64352])

    def test_only_this_attempts_window_is_read(self):
        # an earlier attempt of the same session: a 150k request with 2,000 out, stamped a day before `since`
        self.put([row("old", 1000, 0, 149000, 2000, T0 - 86400), row("m1", 1000, 20000, 0, 1500, T0 + 1),
                  row("m2", 500, 0, 119500, 64352, T0 + 2)])
        got = self.get(stream(R1, R2), total(R1, R2))
        self.assertEqual([r["output_tokens"] for r in got], [1500, 64352])        # no "old"
        self.assertAlmostEqual(self.price(total(R1, R2), got), HAND_TRANSCRIPT, places=6)

    def test_no_transcript_gives_the_streams_requests(self):
        base = total(R1, R2)
        got = self.get(stream(R1, R2), base)
        self.assertEqual(got, reqstats.claude_request_usages(stream(R1, R2).splitlines()))
        self.assertAlmostEqual(self.price(base, got), HAND_STREAM, places=6)

    def test_requests_adding_up_to_more_than_the_total_fall_back_to_the_stream(self):
        # a transcript row of another attempt inside the window (stamped late): its request makes the sum too big
        self.put([row("x", 1000, 0, 149000, 2000, T0 + 1), row("m1", 1000, 20000, 0, 1500, T0 + 2),
                  row("m2", 500, 0, 119500, 64352, T0 + 3)])
        base = total(R1, R2)
        got = self.get(stream(R1, R2), base)
        self.assertEqual(got, reqstats.claude_request_usages(stream(R1, R2).splitlines()))
        flat = self.price(base)
        every_long = flat * 5
        priced = self.price(base, got)
        self.assertGreaterEqual(priced, flat)
        self.assertLessEqual(priced, every_long)

    def test_every_field_is_checked(self):
        for key, bump in (("fresh", 1), ("write", 1), ("read", 1), ("out", 1)):
            rs = [dict(R1), dict(R2)]
            self.put([row("m1", 1000 + (key == "fresh"), 20000 + (key == "write"), 0 + (key == "read"),
                          1500 + (key == "out"), T0 + 1), row("m2", 500, 0, 119500, 64352, T0 + 2)])
            got = self.get(stream(*rs), total(*rs))
            self.assertEqual([r["output_tokens"] for r in got], [4, 4], key)       # one over: the stream's

    def test_a_transcript_missing_its_last_long_request_is_not_cheaper_than_the_stream(self):
        # the process died before the last row was written, and that row is the long request: the merge by message
        # id keeps the stream's copy of it, so its input surcharge stays (without the merge the estimate fell lower)
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1)])
        base = total(R1, R2)
        got = self.get(stream(R1, R2), base)
        self.assertEqual([r["output_tokens"] for r in got], [1500, 4])        # m1 final, m2 as the stream has it
        old = reqstats.claude_request_usages(stream(R1, R2).splitlines())
        self.assertGreaterEqual(self.price(base, got), self.price(base, old))
        self.assertAlmostEqual(self.price(base, got), HAND_STREAM, places=6)

    def test_random_cases_never_go_below_the_old_estimate_or_above_every_request_long(self):
        import random
        rnd = random.Random(int(os.environ.get("SEED_811", "811")))
        n_cases = int(os.environ.get("CASES_811", "300"))
        low = over = 0
        for i in range(n_cases):
            rs = [{"id": f"r{j}", "fresh": rnd.randint(1, 3000), "write": rnd.choice([0, 0, 1000, 20000]),
                   "read": rnd.choice([0, 3000, 30000, 99000, 99999, 100001, 119500, 250000]),
                   "out": rnd.randint(1, 70000)} for j in range(rnd.randint(1, 5))]
            extra = rnd.choice([None, {"fresh": 5, "write": 0, "read": 150000, "out": 900}])      # a built-in helper
            base = total(*rs, *([extra] if extra else []))
            rows = [row(r["id"], r["fresh"], r["write"], r["read"], r["out"], T0 + 1 + j) for j, r in enumerate(rs)]
            mode = rnd.choice(["full", "drop_last", "drop_random", "none", "old_rows"])
            if mode == "drop_last":
                rows = rows[:-1]
            elif mode == "drop_random":
                rows = [x for x in rows if rnd.random() < 0.5]
            elif mode == "old_rows":
                rows = [row("old", 1, 0, 200000, 5, T0 - 99)] + rows
            proj = self.home_claude / "projects" / _slug(self.work)
            proj.mkdir(parents=True, exist_ok=True)
            f = proj / f"{SID}.jsonl"
            if mode == "none":
                f.unlink(missing_ok=True)
            else:
                f.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")
            so = stream(*rs)
            old = self.price(base, reqstats.claude_request_usages(so.splitlines()))
            new = self.price(base, self.get(so, base))
            flat = self.price(base)
            low += new < old - 1e-12
            over += new > flat * 5 + 1e-12
            self.assertGreaterEqual(new, flat - 1e-12)
        print(f"random cases {n_cases}: new below old {low}, above every-request-long {over}")
        self.assertEqual((low, over), (0, 0))

    def test_the_total_may_be_bigger_than_the_requests(self):
        # built-in sub-agents' requests are in `modelUsage` but not in the main conversation's rows
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1), row("m2", 500, 0, 119500, 64352, T0 + 2)])
        base = total(R1, R2, {"fresh": 7, "write": 0, "read": 9000, "out": 300})
        got = self.get(stream(R1, R2), base)
        self.assertEqual([r["output_tokens"] for r in got], [1500, 64352])

    def test_a_sidechain_row_is_not_a_request_of_the_conversation(self):
        side = json.loads(row("s", 1, 0, 200000, 9, T0 + 2))
        side["isSidechain"] = True
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1), json.dumps(side), row("m2", 500, 0, 119500, 64352, T0 + 3)])
        got = self.get(stream(R1, R2), total(R1, R2))
        self.assertEqual([r["output_tokens"] for r in got], [1500, 64352])

    def test_no_total_unreadable_file_or_odd_values_never_raise(self):
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1)])
        s = reqstats.claude_request_usages(stream(R1, R2).splitlines())
        self.assertEqual(self.get(stream(R1, R2), None), s)
        self.assertEqual(self.get(stream(R1, R2), {}), s)
        with mock.patch.dict(os.environ, self.env), mock.patch("builtins.open", side_effect=PermissionError("no")):
            self.assertEqual(reqstats.priced_requests(stream(R1, R2), SID, self.work, T0, total(R1, R2)), s)
        self.assertEqual(self.get(stream(R1, R2), {"input_tokens": "many"}), s)

    def test_long_windows_path_uses_the_scan_path(self):
        # #820's review: usage._scan_path is what opens a long Windows path; the reading goes through it
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1), row("m2", 500, 0, 119500, 64352, T0 + 2)])
        seen = []
        from ccx import usage
        real = usage._scan_path

        def spy(d):
            seen.append(Path(d).name)
            return real(d)
        with mock.patch.object(usage, "_scan_path", spy):
            got = self.get(stream(R1, R2), total(R1, R2))
        self.assertIn(f"{SID}.jsonl", seen)
        self.assertEqual([r["output_tokens"] for r in got], [1500, 64352])

    def test_a_non_haiku_price_does_not_depend_on_the_requests(self):
        base = total(R1, R2)
        self.put([row("m1", 1000, 20000, 0, 1500, T0 + 1, "claude-sonnet-5-5"),
                  row("m2", 500, 0, 119500, 64352, T0 + 2, "claude-sonnet-5-5")])
        got = self.get(stream(R1, R2), base)
        for model in ("claude-sonnet-5-5", "claude-opus-5-5"):
            self.assertEqual(self.price(base, got, model), self.price(base, None, model), model)


class Tx(Base):
    def go(self, plans, *extra, env=None, seat="s", model="haiku", cli_args=(), frm="user"):
        e = {"CCX_CLAUDE_BIN": str(TX), "FAKE_TX_STATE": str(self.hub.parent / "tx-state.json"),
             "FAKE_TX_PLANS": json.dumps(plans), **(env or {})}
        r = self.ccx("run", "--from", frm, "--to", "claude", "--model", model, "--effort", "low", "--review", "off",
                     "--no-fallback", *(["--seat", seat] if seat else []), *cli_args, *extra, "do the thing", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(
            encoding="utf-8"))["attempts"][0]


class TestEndToEnd(Tx):
    PLAN = [{"requests": [R1, R2]}]

    def test_the_long_requests_real_output_is_priced(self):
        a = self.go(self.PLAN)
        self.assertEqual(a["usage"], total(R1, R2))
        self.assertAlmostEqual(a["ae_usd"], HAND_TRANSCRIPT, places=6)

    def test_no_transcript_is_the_old_estimate(self):
        a = self.go(self.PLAN, env={"FAKE_TX_NO_TRANSCRIPT": "1"})
        self.assertAlmostEqual(a["ae_usd"], HAND_STREAM, places=6)

    def test_two_sides_that_disagree_fall_back_and_stay_inside_the_bounds(self):
        a = self.go(self.PLAN, env={"FAKE_TX_SKEW": "2000"})        # transcript fresh input +2,000 a request: > total
        self.assertAlmostEqual(a["ae_usd"], HAND_STREAM, places=6)
        flat = self.price(a["usage"])
        self.assertGreaterEqual(a["ae_usd"], flat)
        self.assertLessEqual(a["ae_usd"], flat * 5)

    def test_a_short_request_attempt_is_the_flat_price(self):
        plan = [{"requests": [R1, {"id": "m3", "fresh": 10, "write": 0, "read": 30000, "out": 900}]}]
        a = self.go(plan)
        self.assertAlmostEqual(a["ae_usd"], self.price(a["usage"]), places=9)

    def test_other_claude_models_are_the_flat_price(self):
        for model, name in (("sonnet", "claude-sonnet-5-5"), ("opus", "claude-opus-5-5")):
            a = self.go([{"model": name, "requests": [R1, R2]}], model=model, seat="s-" + model)
            self.assertAlmostEqual(a["ae_usd"], self.price(a["usage"], model=name), places=9, msg=model)

    def test_a_resumed_attempt_prices_only_its_own_requests(self):
        old = {"id": "old", "fresh": 1000, "write": 0, "read": 149000, "out": 2000}     # attempt 1: a long request
        new_long = {"id": "new", "fresh": 500, "write": 0, "read": 119500, "out": 40000}
        a1 = self.go([{"requests": [old]}, {"requests": [new_long]}])
        a2 = self.go([{"requests": [old]}, {"requests": [new_long]}])
        self.assertEqual(a1["usage"], total(old))
        self.assertEqual(a2["usage"], total(new_long))                       # #817: the growth, this attempt's own
        # flat(new_long) = 50 + 1,195 + 20,000 = 21,245; the 4x surcharge = 84,980 -> $0.106225 (the 40,000 real out)
        self.assertAlmostEqual(a2["ae_usd"], 0.106225, places=6)

    def test_a_provider_run_through_the_claude_cli_is_not_itemised(self):
        e = {"CCX_CLAUDE_BIN": str(TX), "FAKE_TX_STATE": str(self.hub.parent / "tx-p.json"),
             "FAKE_TX_PLANS": json.dumps(self.PLAN), "ZAI_API_KEY": "zk"}
        r = self.ccx("run", "--from", "codex", "--provider", "glm", "--review", "off", "--no-fallback",
                     "--seat", "p", "x", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        a = json.loads((self.hub / "ccx" / "runs" / json.loads(r.stdout)["run_id"] / "run.json").read_text(
            encoding="utf-8"))["attempts"][0]
        self.assertEqual(a["usage"], total(R1, R2))
        self.assertIsNone(a["cost_usd"])                                   # a provider run: no transcript surcharge
        flat = learn.price_usd(Paths(self.hub), a["agent"], a["model"], a["usage"], ts=a.get("t0"))
        self.assertEqual(a["ae_usd"], None if flat is None else round(flat, 6))     # flat: `requests` is not passed

    def test_an_ephemeral_run_reads_no_transcript(self):
        # the fake writes a transcript anyway; an ephemeral run (ccx ask, a review, a quota probe) must not read it
        from ccx.delegate import Request, run
        env = {"CCX_CLAUDE_BIN": str(TX), "FAKE_TX_STATE": str(self.hub.parent / "tx-e.json"),
               "FAKE_TX_PLANS": json.dumps(self.PLAN)}
        with mock.patch.dict(os.environ, env):
            rec = run(Request(to="claude", brief="x", mode="read", cwd=self.work, caller="user", escalate=False,
                              label="ask", model="haiku", effort="low", ephemeral=True, fallback=False), Paths(self.hub))
        a = rec["attempts"][0]
        self.assertAlmostEqual(a["ae_usd"], HAND_STREAM, places=6)


class TestArchiveOrder(Tx):
    def test_the_transcript_is_read_before_after_run_moves_it(self):
        a = self.go(TestEndToEnd.PLAN, "--check", "python -c pass", env={"CCX_NO_AUTO_ARCHIVE": "0"}, frm="codex", seat=None)
        self.assertAlmostEqual(a["ae_usd"], HAND_TRANSCRIPT, places=6)
        archived = self.hub / "ccx" / "archived.jsonl"
        self.assertTrue(archived.exists() and archived.read_text(encoding="utf-8").strip())     # it was archived
        left = [f for f in (self.home_claude / "projects").rglob("*.jsonl")]
        self.assertEqual(left, [])                                  # and the transcript is no longer in place


if __name__ == "__main__":
    unittest.main()
