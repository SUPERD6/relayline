"""#1030: one report call finds the routing skill file once, not once per request; nothing is kept across calls."""
import calendar
import json
import shutil
import sys
import time
from unittest import mock

from test_ccx import Env
from ccx import context, learn, readscope, trial, usage
from ccx.config import paths

USAGE = {"input_tokens": 1234, "cache_write_tokens": 5000, "cached_input_tokens": 150000, "output_tokens": 777}
REQUESTS = [{"input_tokens": 10, "cached_input_tokens": 150000, "output_tokens": 5},       # over 100k: surcharged
            {"input_tokens": 10, "cached_input_tokens": 500, "output_tokens": 5}]
WED_OFFPEAK = calendar.timegm((2026, 12, 9, 12, 0, 0))
WED_PEAK = calendar.timegm((2026, 12, 9, 8, 0, 0))
# (agent, model, extra keyword arguments): in the table by rung, by a part of its name, long prompts, off-peak, unknown
CASES = [
    ("codex", "gpt-6.1-sol", {}),
    ("claude", "claude-opus-5-5", {}),
    ("claude", "haiku", {"requests": REQUESTS}),
    ("claude", "claude-haiku-5-5", {"requests": REQUESTS}),
    ("claude", "claude-haiku-5-5", {}),
    ("deepseek", "deepseek-flash", {"ts": WED_OFFPEAK}),
    ("deepseek", "deepseek-flash", {"ts": WED_PEAK}),
    ("codex", "gpt-6.2-nowhere", {}),
    ("claude", "", {}),
    ("kimi", "kimi-k2", {}),                                                # a provider's own price (settings below)
]


class TestPriceSkillLookup1030(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        self.p.state.mkdir(parents=True, exist_ok=True)
        self.p.settings.write_text('[providers.kimi.prices."kimi-k2"]\ninput = 0.6\ncached = 0.15\noutput = 2.5\n',
                                   encoding="utf-8")
        mod = "ccx_skill_task_routing"
        had = mod in sys.modules
        before = sys.modules.get(mod)

        def restore():                      # a hub copy of the skill loaded by a test must not stay for the next one
            if had:
                sys.modules[mod] = before
            else:
                sys.modules.pop(mod, None)
        self.addCleanup(restore)

    def prices(self):
        return [learn.price_usd(self.p, a, m, USAGE, **kw) for a, m, kw in CASES]

    def test_prices_are_the_same_inside_and_outside_a_call(self):
        outside = self.prices()                       # outside a call: what the code did before this change
        self.assertEqual(readscope.once(self.prices)(), outside)
        self.assertIsNone(outside[CASES.index(("codex", "gpt-6.2-nowhere", {}))])
        self.assertIsNone(outside[CASES.index(("claude", "", {}))])
        self.assertIsNotNone(outside[0])
        self.assertAlmostEqual(learn.price_usd(self.p, "kimi", "kimi-k2", {"input_tokens": 1_000_000}), 0.6)
        # the long-prompt surcharge and the off-peak discount are in the numbers, not only the flat price
        self.assertGreater(learn.price_usd(self.p, "claude", "haiku", USAGE, requests=REQUESTS),
                           learn.price_usd(self.p, "claude", "haiku", USAGE))
        self.assertAlmostEqual(learn.price_usd(self.p, "deepseek", "deepseek-flash", USAGE, ts=WED_PEAK),
                               2 * learn.price_usd(self.p, "deepseek", "deepseek-flash", USAGE, ts=WED_OFFPEAK))

    def test_one_call_looks_the_skill_file_up_once(self):
        with mock.patch.object(learn, "_skill_file", wraps=learn._skill_file) as sf:
            readscope.once(lambda: [self.prices() for _ in range(20)])()
            self.assertEqual(sf.call_count, 1)

    def test_two_calls_do_not_share_the_lookup(self):
        with mock.patch.object(learn, "_skill_file", wraps=learn._skill_file) as sf:
            readscope.once(self.prices)()
            readscope.once(self.prices)()
            self.assertEqual(sf.call_count, 2)

    def test_outside_a_call_every_price_looks_it_up(self):
        with mock.patch.object(learn, "_skill_file", wraps=learn._skill_file) as sf:
            self.prices()
            self.assertEqual(sf.call_count, len(CASES))

    def test_a_skill_file_that_moved_between_two_calls_is_found_by_the_second(self):
        repo_copy = learn._skill_file(self.p, "routing")
        seen = []

        def where():
            learn.price_usd(self.p, "codex", "gpt-6.1-sol", USAGE)
            seen.append(learn.module(self.p, "routing").__file__)
        readscope.once(where)()
        shutil.copytree(repo_copy.parent.parent, self.p.skills / "task-routing")      # now installed in the hub
        readscope.once(where)()
        self.assertNotEqual(seen[0], seen[1])
        self.assertTrue(seen[1].startswith(str(self.p.skills)))

    def test_the_lead_list_looks_the_skill_file_up_once(self):
        now = time.time()
        evs = [{"ts": now - i, "agent": "codex", "role": "lead", "session": f"s{i % 3}", "model": "gpt-6.1-sol",
                "usage": {"input_tokens": 100, "cached_input_tokens": 1000, "output_tokens": 10}} for i in range(40)]
        with mock.patch.object(usage, "lead_events", return_value=(evs, [])), \
                mock.patch.object(learn, "_skill_file", wraps=learn._skill_file) as sf:
            rows = context.sessions(self.p, 24.0)
            self.assertEqual(len(rows), 3)
            self.assertEqual(sf.call_count, 1)

    def test_the_trial_report_looks_the_skill_file_up_once(self):
        t = trial.start(self.p, 7.0, 0.5)
        now = time.time()
        row = {"ts": now - 600, "run_id": "r1", "caller": "codex", "seconds": 300, "trial": t["id"],
               "status": "done", "ae_usd": 0.1}
        with self.p.ledger.open("w", encoding="utf-8", newline="") as h:
            h.write(json.dumps(row) + "\n")
        evs = [{"ts": now - 590 + i, "agent": "codex", "role": "lead", "session": "s", "model": "gpt-6.1-sol",
                "usage": {"input_tokens": 100, "cached_input_tokens": 1000, "output_tokens": 10}} for i in range(40)]
        with mock.patch.object(usage, "codex_events", return_value=(evs, [])), \
                mock.patch.object(learn, "_skill_file", wraps=learn._skill_file) as sf:
            res = trial.summarize(self.p)
            self.assertEqual(res["arms"]["delegated"]["n"], 1)
            self.assertGreater(res["arms"]["delegated"]["lead_usd_mean"], 0)
            self.assertEqual(sf.call_count, 1)
