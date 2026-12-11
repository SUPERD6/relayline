"""#1030: one report call finds the routing skill file once, not once per request; nothing is kept across calls."""
import calendar
import shutil
from unittest import mock

from test_ccx import Env
from ccx import learn, readscope
from ccx.config import paths

USAGE = {"input_tokens": 1234, "cache_write_tokens": 5000, "cached_input_tokens": 150000, "output_tokens": 777}
REQUESTS = [{"input_tokens": 10, "cached_input_tokens": 150000, "output_tokens": 5},       # over 100k: surcharged
            {"input_tokens": 10, "cached_input_tokens": 500, "output_tokens": 5}]
WED_OFFPEAK = calendar.timegm((2026, 12, 9, 12, 0, 0))
WED_PEAK = calendar.timegm((2026, 12, 9, 8, 0, 0))
# (agent, model, extra keyword arguments, price): values taken from the code before this change, bit for bit
CASES = [
    ("codex", "gpt-6.1-sol", {}, 0.037738),                                  # the model is a rung
    ("claude", "claude-opus-5-5", {}, 0.075476),                            # found by a part of its name
    ("claude", "haiku", {"requests": REQUESTS}, 0.0086509),                 # long prompt surcharge
    ("claude", "claude-haiku-5-5", {"requests": REQUESTS}, 0.0086509),
    ("claude", "claude-haiku-5-5", {}, 0.0026369),                          # the same without the request list
    ("deepseek", "deepseek-flash", {"ts": WED_OFFPEAK}, 0.0020388),         # off-peak discount
    ("deepseek", "deepseek-flash", {"ts": WED_PEAK}, 0.0040776),
    ("codex", "gpt-6.2-nowhere", {}, None),                                 # unknown model
    ("claude", "", {}, None),
]


class TestPriceSkillLookup1030(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()

    def prices(self):
        return [learn.price_usd(self.p, a, m, USAGE, **kw) for a, m, kw, _ in CASES]

    def test_prices_are_the_same_inside_and_outside_a_call(self):
        want = [c[3] for c in CASES]
        self.assertEqual(self.prices(), want)
        self.assertEqual(readscope.once(self.prices)(), want)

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
