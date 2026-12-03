"""#844: one report call reads the price table and the merged config once; nothing is kept across calls."""
import copy
from unittest import mock

from test_ccx import Env
from ccx import learn, readscope
from ccx.config import paths

USAGES = [{"input_tokens": 10, "output_tokens": 500},
          {"input_tokens": 3, "cache_write_tokens": 400, "cached_input_tokens": 150000, "output_tokens": 250}]
# (agent, model): in the table by rung, in the table by name, a provider's own price, and not priced at all
CASES = [("claude", "claude-sonnet-5-5"), ("claude", "claude-fable-5-1"), ("codex", "gpt-6.1-sol"),
         ("codex", "gpt-6.2-nowhere"), ("kimi", "kimi-k2"), ("claude", "<synthetic>"), ("claude", "")]


class TestPriceOnce(Env):
    def setUp(self):
        super().setUp()
        self.p = paths()
        p = self.p
        p.state.mkdir(parents=True, exist_ok=True)
        p.settings.write_text('[providers.kimi.prices."kimi-k2"]\ninput = 0.6\ncached = 0.15\noutput = 2.5\n',
                              encoding="utf-8")
        self.tr = learn.module(p, "routing")

    def prices(self):
        return [learn.price_usd(self.p, a, m, u, ts=1796000000.0, requests=[u])
                for a, m in CASES for u in USAGES for _ in range(3)]

    def test_same_prices_with_and_without_the_call_scope(self):
        outside = self.prices()
        inside = readscope.once(self.prices)()
        self.assertEqual(outside, inside)
        self.assertIsNone(outside[CASES.index(("codex", "gpt-6.2-nowhere")) * 6])      # unpriced stays unpriced
        self.assertIsNotNone(outside[CASES.index(("kimi", "kimi-k2")) * 6])           # a provider price is used

    def test_one_read_per_call_and_every_read_outside_one(self):
        real_priors = self.tr.load_priors
        import ccx.config as cfgmod
        with mock.patch.object(self.tr, "load_priors", side_effect=real_priors) as lp, \
                mock.patch.object(cfgmod, "load_config", side_effect=cfgmod.load_config) as lc:
            n = len(self.prices())
            self.assertEqual(lp.call_count, n)                    # outside a report call: as before, a read each time
            lp.reset_mock(); lc.reset_mock()
            readscope.once(self.prices)()
            self.assertEqual(lp.call_count, 1)
            self.assertEqual(lc.call_count, 1)                    # the unpriced models share one merged config

    def test_a_change_between_two_calls_is_seen_by_the_second_and_not_kept(self):
        def price():
            return learn.price_usd(self.p, "kimi", "kimi-k2", {"input_tokens": 1_000_000})
        first = readscope.once(price)()
        self.assertAlmostEqual(first, 0.6)
        self.p.settings.write_text('[providers.kimi.prices."kimi-k2"]\ninput = 0.7\ncached = 0.15\noutput = 2.5\n',
                                   encoding="utf-8")
        self.assertAlmostEqual(readscope.once(price)(), 0.7)       # a new call: the new file
        self.assertAlmostEqual(price(), 0.7)                       # outside a call: always the file

        base = self.tr.load_priors()
        changed = copy.deepcopy(base)
        changed["prices"]["sonnet"] = {**changed["prices"]["sonnet"], "input": changed["prices"]["sonnet"]["input"] * 2}
        use = lambda: learn.price_usd(self.p, "claude", "claude-sonnet-5-5", {"input_tokens": 1_000_000})   # noqa: E731
        with mock.patch.object(self.tr, "load_priors", return_value=base):
            a = readscope.once(use)()
        with mock.patch.object(self.tr, "load_priors", return_value=changed):
            b = readscope.once(use)()
        self.assertAlmostEqual(b, a * 2)
        # inside one call a table that changes under it is not re-read (a call is one snapshot)
        seen = []

        def twice():
            seen.append(use())
            with mock.patch.object(self.tr, "load_priors", return_value=changed):
                seen.append(use())
        with mock.patch.object(self.tr, "load_priors", return_value=base):
            readscope.once(twice)()
        self.assertEqual(seen[0], seen[1])

    def test_nothing_is_left_behind_after_a_call(self):
        readscope.once(self.prices)()
        self.assertIsNone(readscope._rows.get())
