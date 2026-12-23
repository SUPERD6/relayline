"""#1140: a run.json whose `attempts` is not a list of objects (a number, a string, an object, or a list with items
that are not objects: hand-edited or damaged) made `ccx show` of that run raise, and the sweep that `ccx stats` /
`ccx show` / `--wait` run first leave it `running` with no ledger row (or `interrupted` with none). Its attempts are
now read through ledger.attempts_of: a value of the wrong shape counts as no attempts, an item that is not an object
as no attempt, the rest as before. Hand-made records on a throwaway hub; no agent CLI is run."""
import json
import time

from test_recover_final_lock_1132 import FinalLockEnv

from ccx import delegate, ledger, receipt, recover

GOOD = {"agent": "codex", "rung": "codex:m:low", "model": "m", "ok": True, "kind": "ok", "seconds": 2.0,
        "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 5, "cache_write_tokens": 1},
        "ae_usd": 0.001, "cost_usd": None, "session_id": "s-good"}
# name -> (attempts, how many of them are readable attempts)
SHAPES = {"number": (5, 0), "string": ("abc", 0), "object": ({"agent": "codex", "rung": "x"}, 0),
          "mixed list": (["x", GOOD, None, 7, [GOOD]], 1)}


class AttemptsEnv(FinalLockEnv):
    def put(self, state, attempts, **extra):
        rid, d = self.run_dir(state, self.dead_pid(), **extra)
        rec = ledger.load_run(self.p, rid)
        rec["attempts"] = attempts
        ledger.write_record(d, rec)
        return rid, d

    def show(self, *args):
        r = self.ccx("show", *args)
        self.assertNotIn("Traceback", r.stderr, args)
        self.assertEqual(r.returncode, 0, (args, r.stdout[-400:], r.stderr[-800:]))
        return r


class TestAttemptsOf(AttemptsEnv):
    def test_shapes(self):
        self.assertEqual(ledger.attempts_of({"attempts": [GOOD, GOOD]}), [GOOD, GOOD])
        self.assertEqual(ledger.attempts_of({}), [])
        self.assertEqual(ledger.attempts_of({"attempts": None}), [])
        self.assertEqual(ledger.attempts_of("not a record"), [])
        for name, (att, n) in SHAPES.items():
            got = ledger.attempts_of({"attempts": att})
            self.assertEqual(len(got), n, name)
            self.assertTrue(all(a is GOOD for a in got), name)

    def test_the_record_is_not_changed(self):
        rec = {"attempts": ["x", GOOD]}
        ledger.attempts_of(rec)
        self.assertEqual(rec, {"attempts": ["x", GOOD]})


class TestReadersOfAClosedRecord(AttemptsEnv):
    """Entry A of #1140: the receipt (`compact`) and the ledger row (`_slim`) of a closed record."""

    def test_compact_and_row(self):
        for name, (att, n) in SHAPES.items():
            with self.subTest(name):
                rid, _ = self.put("finished", att)
                rec = ledger.load_run(self.p, rid)
                out = delegate.compact(rec)
                want = ledger.sum_usage([GOOD] * n)
                self.assertEqual(out["tokens"], want)
                row = ledger._slim(rec, {})
                self.assertEqual((row["attempts"], row["usage"]), (n, want))
                self.assertEqual(row["rungs"], ["codex:m:low"] * n)
                self.assertEqual(row["seconds"], 2.0 * n)

    def test_ccx_show(self):
        for name, (att, n) in SHAPES.items():
            with self.subTest(name):
                rid, _ = self.put("finished", att)
                res = json.loads(self.show(rid).stdout)
                self.assertEqual(res["tokens"]["output"], 5 * n)
                self.show(rid, "--full")
                self.show(rid, "--wait", "0")          # the polling path reads the record the same way


KINDS = {   # kind -> what else a record of that kind has (None: no `kind` at all)
    "ok": {}, None: {}, "check_failed": {"check": {"cmd": "pytest -q", "exit": 1, "passed": False}},
    "auth": {"error": "not logged in"}, "policy": {}, "review_issues": {"review": {"verdict": "issues"}},
    "no_changes": {"result": {"status": "done"}}, "interrupted": {"state": "interrupted", "error": "interrupted"},
}


class TestShowOfEveryKind(AttemptsEnv):
    """A receipt says more for a run that did not succeed (a hint per kind, withheld variables): `ccx show` and
    `ccx show --wait 0` of every bad shape x ok true / false x a kind of each sort, beside a record of the usual shape."""

    def test_grid(self):
        import contextlib
        import io
        from ccx import cli
        pid = self.dead_pid()
        shapes = {**SHAPES, "usual": ([GOOD], 1)}
        for name, (att, n) in shapes.items():
            for ok in (True, False):
                for kind, extra in KINDS.items():
                    with self.subTest(shape=name, ok=ok, kind=kind):
                        rid, d = self.run_dir(extra.get("state", "finished"), pid,
                                              **{k: v for k, v in extra.items() if k != "state"})
                        rec = ledger.load_run(self.p, rid)
                        rec.update(attempts=att, ok=ok, kind=kind)
                        if kind is None:
                            del rec["kind"]
                        ledger.write_record(d, rec)
                        for args in ((), ("--wait", "0")):
                            out = io.StringIO()
                            with contextlib.redirect_stdout(out):
                                code = cli.main(["show", rid, *args])
                            self.assertEqual(code, 0, args)
                            res = json.loads(out.getvalue())
                            # review_issues with a session: a fix round is due, so `--wait 0` answers "running"
                            if "tokens" in res:
                                self.assertEqual(res["tokens"]["output"], 5 * n, args)
                            else:
                                self.assertEqual((kind, args, res["status"]), ("review_issues", ("--wait", "0"),
                                                                               "running"))


UNPRICED = {**GOOD, "ae_usd": None}          # used tokens, no price: its cost is unknown (learn.cost_unknown)


class TestMaxUsdPart(AttemptsEnv):
    """#1153's last point: with a `--max-usd` cap and an attempt (or the review) whose cost is unknown, the receipt says
    the cap holds for the known part only, and `_spent` sums that part over the attempts."""

    def receipt(self, attempts, **extra):
        rid, d = self.run_dir("finished", self.dead_pid(), max_usd_cap=1.0, **extra)
        rec = ledger.load_run(self.p, rid)
        rec["attempts"] = attempts
        ledger.write_record(d, rec)
        return delegate.compact(ledger.load_run(self.p, rid))[delegate.KEY_UNPRICED]

    def test_an_unpriced_attempt_beside_an_item_that_is_not_one(self):
        # not a resumed run: the list itself holds the unpriced attempt that turns the note on
        got = self.receipt(["x", GOOD, None, UNPRICED])
        self.assertEqual((got["known_usd"], got["unknown_attempts"]), (0.001, 1))

    def test_a_review_whose_cost_is_unknown(self):
        for name, (att, n) in SHAPES.items():
            with self.subTest(name):
                got = self.receipt(att, review={"verdict": "pass", "usd": 0.002, "usd_unknown": 1})
                self.assertEqual((got["known_usd"], got["unknown_attempts"]), (round(0.001 * n + 0.002, 4), 1))

    def test_a_usual_record_is_counted_as_before(self):
        got = self.receipt([GOOD, UNPRICED, GOOD], review={"verdict": "pass", "usd": 0.002, "usd_unknown": 1})
        self.assertEqual((got["known_usd"], got["unknown_attempts"]), (0.004, 2))

    def test_human_summary_cost(self):
        for name, (att, n) in {**SHAPES, "usual": ([GOOD, GOOD], 2)}.items():
            with self.subTest(name):
                rec = {"attempts": att, "review": {"usd": 0.002}}
                self.assertAlmostEqual(receipt._usd(rec, rec), 0.001 * n + 0.002)
                self.assertAlmostEqual(receipt._spent(rec), 0.001 * n + 0.002)


class TestShowAny(AttemptsEnv):
    def test_a_bad_record_beside_a_good_one(self):
        import contextlib
        import io
        from ccx import cli
        pid = self.dead_pid()
        ids = {}
        for name, (att, n) in {**SHAPES, "usual": ([GOOD], 1)}.items():
            rid, d = self.run_dir("finished", pid)
            rec = ledger.load_run(self.p, rid)
            rec["attempts"] = att
            ledger.write_record(d, rec)
            ids[rid] = n
        good = list(ids)[-1]
        for bad in list(ids)[:-1]:
            with self.subTest(bad):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(["show", bad, good, "--any"]), 0)
                res = json.loads(out.getvalue())
                self.assertEqual(res["running"], [])
                self.assertEqual(sorted(r["run_id"] for r in res["finished"]), sorted([bad, good]))


class TestSweepClosesIt(AttemptsEnv):
    """Entry B of #1140: the sweep claims final.lock, then must not stop half way on the attempts."""

    def check_closed(self, rid, d, n):
        rec = ledger.load_run(self.p, rid)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("interrupted", "interrupted", False))
        rows = self.rows(rid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["attempts"], n)
        self.assertFalse(recover.closing_stuck(self.p, rid))
        self.assertFalse(recover.row_missing(self.p, rid))
        self.assertEqual(sorted(f.name for f in d.iterdir() if f.name.startswith("final.lock")), ["final.lock"])

    def test_sweep(self):
        for name, (att, n) in SHAPES.items():
            with self.subTest(name):
                rid, d = self.put("running", att)
                self.assertEqual(recover.sweep(self.p), [rid])
                self.check_closed(rid, d, n)
                self.assertEqual(ledger.load_run(self.p, rid)["attempts"], att)     # no attempt to add: left as it was
                self.assertEqual(recover.sweep(self.p), [])

    def test_an_attempt_in_progress_is_added(self):
        # its ccx died in the middle of an attempt: that attempt is recorded. `current.n` is the length of the list
        # when the attempt began (another shape: 0). A list keeps its items, the new attempt after them; another shape
        # gives way to a list of the new attempt alone
        for name, (att, n) in SHAPES.items():
            with self.subTest(name):
                cur = {"n": len(att) if isinstance(att, list) else 0, "agent": "codex", "cli": "codex", "model": "m",
                       "rung": "codex:m:high", "t0": time.time() - 30}
                rid, d = self.put("running", att, current=cur)
                self.assertEqual(recover.sweep(self.p), [rid])
                self.check_closed(rid, d, n + 1)
                stored = ledger.load_run(self.p, rid)["attempts"]
                self.assertEqual(stored[:-1], att if isinstance(att, list) else [])
                self.assertEqual((stored[-1]["rung"], stored[-1]["recovered"]), ("codex:m:high", True))
                self.assertEqual(len(ledger.attempts_of({"attempts": stored})), n + 1)
                self.assertEqual(self.rows(rid)[0]["rungs"], ["codex:m:low"] * n + ["codex:m:high"])

    def test_an_attempt_already_recorded_is_not_added_again(self):
        # the list held "x" when the attempt began (n = 1) and the attempt was recorded after it: two items, one of
        # them readable. Comparing n with the readable count (1 <= 1) would add the same attempt a second time
        cur = {"n": 1, "agent": "codex", "cli": "codex", "model": "m", "rung": "codex:m:high", "t0": time.time() - 30}
        rid, d = self.put("running", ["x", GOOD], current=cur)
        self.assertEqual(recover.sweep(self.p), [rid])
        self.check_closed(rid, d, 1)
        self.assertEqual(ledger.load_run(self.p, rid)["attempts"], ["x", GOOD])
        self.assertEqual(self.rows(rid)[0]["rungs"], ["codex:m:low"])

    def test_commands_that_sweep_first(self):
        good, _ = self.run_dir("finished", self.dead_pid())
        ledger.append(self.p, ledger.load_run(self.p, good))
        bad = []
        for att, _n in SHAPES.values():
            bad.append(self.put("running", att)[0])
        self.show(good)                                  # the sweep it runs first closes every bad one
        for rid in bad:
            self.assertEqual(ledger.load_run(self.p, rid)["state"], "interrupted")
            self.assertEqual(len(self.rows(rid)), 1)
            self.show(rid)
        r = self.ccx("stats")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertNotIn("Traceback", r.stderr)


class TestNormalRecordUnchanged(AttemptsEnv):
    """The control: a record of the usual shape gives the same receipt and row as before."""

    def test_two_attempts(self):
        second = {**GOOD, "rung": "codex:m:high", "kind": "policy", "seconds": 3.0, "ae_usd": 0.002,
                  "usage": {"input_tokens": 1, "cached_input_tokens": 0, "output_tokens": 2, "cache_write_tokens": 0}}
        rid, _ = self.put("finished", [GOOD, second])
        rec = ledger.load_run(self.p, rid)
        out = delegate.compact(rec)
        self.assertEqual(out["tokens"], {"input": 12, "cache_write": 1, "cached": 4, "output": 7})
        self.assertEqual(out["escalated"], "codex:m:low -> codex:m:high")
        self.assertEqual(out["policy_blocked"], 1)
        row = ledger._slim(rec, {})
        self.assertEqual((row["attempts"], row["rungs"], row["seconds"], row["ae_usd"]),
                         (2, ["codex:m:low", "codex:m:high"], 5.0, 0.003))
        self.assertEqual(row["ae_by_agent"], {"codex": 0.003})
        self.assertEqual(row["sessions"], ["s-good"])
        self.assertEqual(row["usage4"], {"input_tokens": 11, "cached_input_tokens": 4, "output_tokens": 7,
                                         "cache_write_tokens": 1})

    def test_sweep_of_a_normal_record(self):
        rid, d = self.put("running", [GOOD])
        self.assertEqual(recover.sweep(self.p), [rid])
        rows = self.rows(rid)
        self.assertEqual((len(rows), rows[0]["attempts"], rows[0]["rungs"]), (1, 1, ["codex:m:low"]))
        self.assertEqual(ledger.load_run(self.p, rid)["attempts"], [GOOD])   # left as it was

