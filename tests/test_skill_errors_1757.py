"""#1757, #1759: an installed task-routing copy that breaks with any error, not only a TypeError, does not end a run or
drop a rule without a word: it is said, kept in the run record, and the run goes on."""
import io
import json
import re
import shutil
import time
from contextlib import redirect_stderr
from unittest import mock

from test_learn_signature_1565 import LUNA, NAMED, OLD, SkillCopy
from ccx import delegate, leadmodel, learn, plan, queue, review
from ccx.config import load_config

ASTRA = "gpt-6.3-astra"
UNAVAILABLE = """
def unavailable(state, agent, model, cli=None):
    raise KeyError("boom in unavailable")
"""
MARK = """
def mark_unavailable(state, agent, model, cli=None):
    raise KeyError("boom in mark_unavailable")
"""
TABLE = """
def load_priors(path=None):
    raise KeyError("boom in load_priors")
"""
STATE = """
def load_state():
    raise KeyError("boom in load_state")
"""
ROUTE = """
def route(*a, **kw):
    raise TypeError("boom in route")
"""


class TestSkillErrors(SkillCopy):
    def request(self, **kw):
        return delegate.Request(**{"brief": "x", "to": "codex", "mode": "read", "cwd": self.work, **kw})

    def first(self, req, max_esc=1):
        err = io.StringIO()
        with redirect_stderr(err):
            got = delegate.first_plan(req, self.p, load_config(self.p), max_esc)[0]
        return [x["rung"] for x in got], err.getvalue()

    # ---- #1757: a quota fallback and a swap
    def test_a_quota_fallback_goes_on(self):
        """`ccx ask`: the whole way, from the quota stop to the other agent's answer."""
        self.install(UNAVAILABLE)
        r = self.ccx("ask", "--from", "user", "--to", "claude", "--model", "opus", "--effort", "high", "why?",
                     env={"FAKE_STATUS_CLAUDE": "quota"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = json.loads((self.p.runs / json.loads(r.stdout)["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude", "codex"])
        for where in (rec["route"]["routing_error"], r.stderr):
            self.assertIn("KeyError: 'boom in unavailable'", where)
            self.assertIn(str(self.script), where)
        self.assertEqual(r.stderr.count("boom in unavailable"), 1, r.stderr)

    def test_a_mark_still_counts(self):
        self.install(UNAVAILABLE)
        tr = learn.module(self.p, "routing")
        tr.save_state({**tr.load_state(), "unavailable": {f"codex:{LUNA}": {"ts": 0, "cli": ""}}})
        err = []
        self.assertTrue(learn.is_unavailable(self.p, "codex", LUNA, err.append))
        self.assertFalse(learn.is_unavailable(self.p, "codex", "gpt-6.1-sol", err.append))
        self.assertEqual({type(e) for e in err}, {learn.SkillError})
        self.assertIn(f"codex:{LUNA}", tr.load_state()["unavailable"])

    def test_a_table_that_cannot_be_read_compares_nobody_and_says_so(self):
        self.install(TABLE)
        err = []
        self.assertIsNone(learn.as_able(self.p, "claude", "opus", "high", "codex", failed=err.append))
        self.assertIn("boom in load_priors", str(err[0]))

    def test_a_model_that_cannot_be_marked_is_still_swapped(self):
        self.install(MARK)
        r = self.ccx(*NAMED, "a", env={"FAKE_UNSUPPORTED": LUNA})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertIn("boom in mark_unavailable", out["route"]["routing_error"])
        self.assertIn("boom in mark_unavailable", r.stderr)

    def test_a_model_found_missing_without_the_state_or_the_table(self):
        """Without the state another model is taken; without the table nobody can say which: said, not silent."""
        for extra, code in ((STATE, 0), (TABLE, 2)):
            with self.subTest(extra):
                shutil.rmtree(self.p.skills / "task-routing", ignore_errors=True)
                self.install(extra)
                r = self.ccx(*NAMED, "a", env={"FAKE_UNSUPPORTED": LUNA})
                self.assertEqual(r.returncode, code, r.stdout + r.stderr)
                broke = re.search(r"boom in \w+", extra)[0]
                self.assertIn(broke, json.loads(r.stdout)["route"]["routing_error"])
                self.assertEqual(r.stderr.count(broke), 1, r.stderr)

    def test_a_marked_model_without_the_table_is_left_as_planned(self):
        self.install(TABLE)
        tr = learn.module(self.p, "routing")
        tr.save_state({**tr.load_state(), "unavailable": {f"codex:{LUNA}": {"ts": time.time(), "cli": ""}}})
        for risk in ("low", "critical"):
            req = self.request(model=LUNA, effort="low", risk=risk)
            self.assertEqual(len(self.first(req, 0)[0]), 1)
            self.assertIn("boom in load_priors", req.route["routing_error"])

    def damage(self, how):
        shutil.rmtree(self.p.skills / "task-routing", ignore_errors=True)
        self.install("")
        table = self.p.skills / "task-routing" / "data" / "priors.toml"
        text = table.read_text(encoding="utf-8")
        if how == "empty":
            text = ""
        elif how == "a number":
            text = re.sub(r"\[prices\.gpt-6-luna\]\n(\w.*\n)+", "[prices]\ngpt-6-luna = 3\n", text)
        elif how == "a multiplier":
            text = text.replace("[prices.gpt-6-luna]\n", '[prices.gpt-6-luna]\ncache_write_5m_mult = "x"\n')
        elif how == "model_prices":
            text = "model_prices = 3\n" + re.sub(r"(?m)^\[model_prices\]\n(.+\n)*", "", text)
        elif how == "a word":
            text = re.sub(r"theta = ([\d.]+)", r'theta = "\1"', text)
        else:
            text = re.sub(rf"\b{how} = [-\"\w.]+(, |\n)", "", text)
        table.write_text(text, encoding="utf-8", newline="")
        learn._load.cache_clear()

    def test_a_damaged_table_is_a_table_that_cannot_be_read(self):
        for how in ("empty", "theta", "effort", "a word"):
            with self.subTest(how):
                self.damage(how)
                tr = learn.module(self.p, "routing")
                tr.save_state({**tr.load_state(), "unavailable": {f"codex:{LUNA}": {"ts": time.time(), "cli": ""}}})
                req = self.request(model=LUNA, effort="low")
                self.assertEqual(self.first(req, 0)[0], [f"codex:{LUNA}:low"])
                self.assertIn("cannot be used: TypeError" if how == "a word" else "cannot be used: KeyError", req.route["routing_error"])
                said = []
                self.assertEqual(learn.not_routine(self.p, "codex", ASTRA, "low", said.append), "xhigh")     # ccx's own says
                self.assertEqual(len(said), 1)
                with self.assertRaises(learn.SkillError):
                    learn.pick(self.p, 3.0, ["codex"], "balanced", risk="critical")

    def test_the_answer_is_kept_when_nobody_knows_its_price(self):
        for how in ("empty", "input", "a number", "a multiplier", "model_prices"):
            with self.subTest(how):
                self.damage(how)
                r = self.ccx(*NAMED, "a")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                run = json.loads((self.p.runs / json.loads(r.stdout)["run_id"] / "run.json").read_text(encoding="utf-8"))
                self.assertEqual((run["state"], run["attempts"][0]["ae_usd"]), ("finished", None))

    def test_a_rung_without_a_price_costs_only_its_own(self):
        """Another agent's: what was learned is still written, and other models keep their price."""
        self.install("")
        table = self.p.skills / "task-routing" / "data" / "priors.toml"
        text = table.read_text(encoding="utf-8")
        table.write_text(text.replace('theta = 2.5, price = "haiku"', "theta = 2.5"), encoding="utf-8", newline="")
        self.assertNotEqual(text, table.read_text(encoding="utf-8"))
        learn._load.cache_clear()
        used = {"input_tokens": 1000}
        self.assertGreater(learn.price_usd(self.p, "codex", LUNA, used), 0)
        self.assertIsNone(learn.price_usd(self.p, "claude", "haiku", used))
        record = {"route": {"b": 3}, "attempts": [{"agent": "codex", "model": LUNA, "effort": "low"}]}
        self.assertEqual(len(learn.record_outcomes(self.p, record, True)), 1)

    def test_a_price_the_person_wrote_wrong_is_unknown(self):
        row = {"input": 1, "cached": 1, "output": 1, "cache_write_5m_mult": "x"}
        with mock.patch.object(learn, "_own_prices", return_value=lambda agent, model: row):
            self.assertIsNone(learn.price_usd(self.p, "mine", "m", {"input_tokens": 1}))

    def test_a_handoff_goes_on_without_a_pick(self):
        self.install(STATE)
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(leadmodel.difficulty(self.p, minutes=20))
        self.assertIn("boom in load_state", err.getvalue())

    def test_a_rubric_the_copy_breaks_on(self):
        self.install("def difficulty(*a):\n    raise KeyError('boom in difficulty')\n")
        with self.assertRaisesRegex(learn.SkillError, "boom in difficulty"):
            learn.difficulty(self.p, {"clarity": "goal"})
        with self.assertRaisesRegex(ValueError, "clarity is one of spec, goal, unknown, not 'gaol'"):
            learn.difficulty(self.p, {"clarity": "gaol"})               # the person's word, not a broken copy

    def test_a_state_that_cannot_be_read_marks_nobody_and_says_so(self):
        self.install(STATE)
        err = []
        self.assertFalse(learn.is_unavailable(self.p, "codex", LUNA, err.append))
        self.assertIn("boom in load_state", str(err[0]))

    def test_minutes_without_the_state(self):
        """Nothing starts, in words, and a queue piece has not failed for it."""
        self.install(STATE)
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--minutes", "20", "--mode", "read", "--new", "a")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("boom in load_state", r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.ccx("q", "add", "--to", "codex", "--minutes", "20", "--mode", "read", "read a file")
        r = self.ccx("q", "run")
        self.assertIn("nothing new was started", r.stdout, r.stderr)
        piece = next(iter(queue.load(self.work)["items"].values()))
        self.assertEqual((piece["status"], piece.get("failures") or 0), ("todo", 0))

    def test_nobody_to_go_on_is_not_called_picked(self):
        """Agents without a model are asked only for the reason."""
        self.install(ROUTE)
        req, err = self.request(to="claude", route={"b": 4.0, "tradeoff": "save"}, tier="T2"), io.StringIO()
        with mock.patch.object(plan, "_switch_candidates", return_value=({}, [], [])), \
                mock.patch.object(plan, "_without_a_model", return_value=["gemini"]), redirect_stderr(err):
            self.assertIsNone(plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"}, why={}))
        self.assertIn("boom in route", err.getvalue())
        self.assertNotIn("is picked", err.getvalue())

    def test_a_pick_that_breaks_in_another_way_is_said_too(self):
        for extra in (ROUTE.replace("TypeError", "KeyError"), TABLE.replace("KeyError", "ValueError"), STATE,
                      ROUTE.replace("raise TypeError(\"boom in route\")", "return {\"boom in route\": 1}")):
            with self.subTest(extra), mock.patch.object(plan, "_switch_candidates", return_value=({}, ["codex"], [])):
                shutil.rmtree(self.p.skills / "task-routing", ignore_errors=True)
                learn._load.cache_clear()
                self.install(extra)
                req = self.request(to="claude", route={"b": 4.0, "tradeoff": "save"}, tier="T2", mode="write")
                err = io.StringIO()
                with redirect_stderr(err):
                    fb = plan._fallback_target(req, self.p, load_config(self.p), {"agent": "claude", "tier": "T2"})
                self.assertEqual((fb["agent"], fb["tier"]), ("codex", "T2"))
                self.assertRegex(req.route["fallback"]["routing_error"], "boom in|KeyError: 'pick'")
                self.assertRegex(err.getvalue(), "boom in|KeyError: 'pick'")

    def test_a_resumed_piece_does_not_report_the_dropped_pick(self):
        self.install(OLD)
        self.ccx("q", "add", "--to", "codex", "--minutes", "20", "--mode", "read", "read a file")
        first = json.loads(self.ccx("q", "run").stdout)
        self.assertIn("not_considered", json.dumps(first))
        piece, run = next(iter(queue.load(self.work)["items"].items()))
        queue.update(self.work, piece, status="todo", resume=True, run=run["run"])
        r = self.ccx("q", "run")
        self.assertIn("restored", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("not_considered", r.stdout)

    # ---- #1759: critical work and reviews
    def test_critical_work_keeps_its_effort_without_the_installed_table(self):
        self.install(TABLE)
        for effort in ("low", "medium", "high"):
            req = self.request(tier="T1", risk="critical")
            cfg = load_config(self.p)
            cfg["tiers"]["T1"]["codex"] = {"model": ASTRA, "effort": effort}
            err = io.StringIO()
            with redirect_stderr(err):
                got = delegate.first_plan(req, self.p, cfg, 0)[0]
            self.assertEqual([x["rung"] for x in got], [f"codex:{ASTRA}:xhigh"])
            self.assertIn("boom in load_priors", req.route["routing_error"])
            self.assertEqual(err.getvalue().count("boom in load_priors"), 1, err.getvalue())

    def test_an_older_table_without_these_efforts_or_marks(self):
        self.install("")
        table = self.p.skills / "task-routing" / "data" / "priors.toml"
        kept = [x for x in table.read_text(encoding="utf-8").splitlines(True) if "routine = true" not in x]
        table.write_text("".join(kept), encoding="utf-8", newline="")
        self.assertNotIn("low", [r["effort"] for r in learn.module(self.p, "routing").load_priors()["rungs"]
                                 if r["model"] == ASTRA])
        said = []
        self.assertEqual(learn.not_routine(self.p, "codex", ASTRA, "low", said.append), "xhigh")
        self.assertEqual(said, [])

    def test_a_table_that_rates_the_effort_itself_is_believed(self):
        self.install("")
        table = self.p.skills / "task-routing" / "data" / "priors.toml"
        table.write_text(re.sub(", routine = true", "", table.read_text(encoding="utf-8")), encoding="utf-8", newline="")
        self.assertEqual(learn.not_routine(self.p, "codex", ASTRA, "low"), "low")

    def test_a_broken_climb_does_not_stop_the_run(self):
        """T1 and T2 become one rung at critical risk, so the climb is asked for: by `careful`."""
        self.install(STATE)
        cfg = load_config(self.p)
        cfg["tiers"]["T1"]["codex"], cfg["tiers"]["T2"]["codex"] = ({"model": ASTRA, "effort": e} for e in ("low", "medium"))
        req, err = self.request(tier="T1", risk="critical"), io.StringIO()
        with redirect_stderr(err):
            got = delegate.first_plan(req, self.p, cfg, 1)[0]
        self.assertEqual([x["rung"] for x in got], [f"codex:{ASTRA}:xhigh"])
        self.assertIn("boom in load_state", req.route["routing_error"])
        self.assertEqual(err.getvalue().count("boom in load_state"), 1, err.getvalue())

    def test_a_named_model_without_its_climb_says_so(self):
        self.install(STATE)
        req = self.request(model=LUNA, effort="low")
        rungs, err = self.first(req)
        self.assertEqual(rungs, [f"codex:{LUNA}:low"])
        self.assertIn("boom in load_state", req.route["routing_error"])
        self.assertIn("boom in load_state", err)

    def test_reviewers_are_told_once(self):
        self.install(TABLE)
        err = io.StringIO()
        with redirect_stderr(err):
            got = review.at_full_effort(self.p, load_config(self.p), [("codex", ASTRA, "low"), ("codex", ASTRA, "high"),
                                                                    ("claude", "opus", "high")])
        self.assertEqual(got, [("codex", ASTRA, "xhigh"), ("claude", "opus", "high")])
        self.assertEqual(err.getvalue().count("boom in load_priors"), 1, err.getvalue())

    def test_the_shipped_copy_says_nothing(self):
        for req in (self.request(tier="T2", risk="critical"), self.request(model=ASTRA, effort="low", risk="critical")):
            self.assertEqual(self.first(req)[1], "")
            self.assertNotIn("routing_error", req.route or {})
