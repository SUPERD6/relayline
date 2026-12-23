"""#885: `dsh`'s models are rated in the price table under another agent name (the adapter's `rated_as`), so a model it
cannot use finds its rating there for the swap (`learn.substitute`). The refusal for an unrated model
(`learn.unrated_refusal`) is left as it was for dsh, pending the maintainer's yes (see TestRefusal).
What it does not do, pinned here too: no auto pick changes (routing only lists the table's own rung agents, and
`dsh` is not one), no outcome of a `dsh` run is learned on the other agent's rung, and an agent whose adapter says
nothing is read as before. The skill's priors and state are replaced in memory: nothing reads or writes a hub."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import agents, learn  # noqa: E402
from ccx.config import Paths  # noqa: E402


class Env(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="c885-")
        self.addCleanup(t.cleanup)
        self.p = Paths(Path(t.name) / "hub")
        self.tr = learn.module(self.p, "routing")
        self.real = self.tr.load_priors()
        self.state = {"offsets": {}, "counts": {}, "outcomes": [], "unavailable": {}}
        self.priors = copy.deepcopy(self.real)
        for name, val in (("load_priors", lambda *a, **k: self.priors), ("load_state", lambda *a, **k: self.state)):
            patcher = mock.patch.object(self.tr, name, val)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_rung(self, agent, model, effort, theta):
        self.priors["rungs"].append({"agent": agent, "model": model, "effort": effort, "theta": theta,
                                     "price": "deepseek-flash"})


class TestWhereTheRatingIs(unittest.TestCase):
    def test_the_adapter_says_it_and_nothing_else_does(self):
        self.assertEqual(agents.get("dsh").rated_as, "deepseek")
        for name in agents.NAMES:
            if name != "dsh":
                self.assertEqual(agents.get(name).rated_as, "", name)       # the others are rated under their own name
        self.assertEqual(learn.rated_as("dsh"), "deepseek")
        self.assertEqual(learn.rated_as("codex"), "codex")
        self.assertEqual(learn.rated_as("a-provider-or-unknown"), "a-provider-or-unknown")


class TestSwap(Env):
    def test_a_second_rated_model_is_found_for_dsh_as_for_its_rating_name(self):
        """Today the shipped table has one DeepSeek model, so no swap exists either way; with a second one the
        answer for dsh is the one for `deepseek`, not None (the bug)."""
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        want = ("deepseek-next", "high")
        self.assertEqual(learn.substitute(self.p, "deepseek", "deepseek-flash", "high"), want)
        self.assertEqual(learn.substitute(self.p, "dsh", "deepseek-flash", "high"), want)

    def test_the_marks_and_the_allow_list_are_the_agents_own(self):
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        self.add_rung("deepseek", "deepseek-last", "high", 7.5)
        self.state["unavailable"]["dsh:deepseek-next"] = {"ts": 9e12, "cli": ""}     # this agent cannot use it
        self.assertEqual(learn.substitute(self.p, "dsh", "deepseek-flash", "high")[0], "deepseek-last")
        self.assertEqual(learn.substitute(self.p, "deepseek", "deepseek-flash", "high")[0], "deepseek-next")
        self.assertIsNone(learn.substitute(self.p, "dsh", "deepseek-flash", "high", allow=lambda m: False))

    def test_a_model_the_table_does_not_rate_is_not_swapped(self):
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        self.assertIsNone(learn.substitute(self.p, "dsh", "deepseek-v4-pro", "max"))     # no rung: ability unknown

    def test_the_shipped_table_swaps_nothing_for_dsh_as_before(self):
        for model, effort in (("deepseek-flash", "low"), ("deepseek-flash", "max"), ("deepseek-v4-pro", "max")):
            self.assertIsNone(learn.substitute(self.p, "dsh", model, effort), model)

    def test_an_agent_with_its_own_rungs_is_read_as_before(self):
        before = learn.substitute(self.p, "codex", "gpt-6.1-sol", "medium")
        self.assertEqual(before, ("gpt-6-astra", "xhigh"))
        self.assertIsNone(learn.substitute(self.p, "antigravity", "pro", "default"))      # no rating, no mapping

    def test_a_dsh_rung_of_its_own_wins_over_the_mapping(self):
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        self.add_rung("dsh", "dsh-only", "high", 4.0)
        self.add_rung("dsh", "dsh-better", "high", 8.0)
        self.assertEqual(learn.substitute(self.p, "dsh", "dsh-only", "high"), ("dsh-better", "high"))
        self.assertIsNone(learn.substitute(self.p, "dsh", "deepseek-flash", "high"))     # not rated under its own name


class TestRefusal(Env):
    def test_the_refusal_for_dsh_stays_as_it_was_until_the_maintainer_says_yes(self):
        """`unrated_refusal` does not look under `rated_as`: it would put a sentence on dsh's default top tier
        (`dsh:deepseek-v4-pro:max`, which the table does not rate), a default behaviour change #885 asks to confirm
        first. The swap above does look; this is pinned so changing it is a decision, not a side effect."""
        for model in ("deepseek-flash", "deepseek-v4-pro", "whatever"):
            self.assertIsNone(learn.unrated_refusal(self.p, "dsh", model), model)
        self.assertIn("did not swap", learn.unrated_refusal(self.p, "deepseek", "deepseek-v4-pro"))

    def test_dsh_default_top_tier_model_is_not_swapped_either(self):
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        self.assertIsNone(learn.substitute(self.p, "dsh", "deepseek-v4-pro", "max"))

    def test_the_other_agents_read_as_before(self):
        self.assertIn("did not swap", learn.unrated_refusal(self.p, "codex", "typo"))
        self.assertIsNone(learn.unrated_refusal(self.p, "codex", "gpt-6.1-sol"))
        self.assertIsNone(learn.unrated_refusal(self.p, "antigravity", "anything"))     # nothing rated: nothing claimed


class TestNoPickChanges(Env):
    def test_dsh_is_no_rung_agent_so_routing_never_lists_it(self):
        self.assertNotIn("dsh", {r["agent"] for r in self.priors["rungs"]})
        agents_in_play = ["codex", "claude", "gemini", "deepseek"]
        before = self.tr.route(5.0, self.priors, self.state, agents_in_play, tradeoff="save")
        self.assertNotIn("dsh", {r["agent"] for r in before["rows"]})
        self.add_rung("deepseek", "deepseek-next", "high", 6.5)
        learn.substitute(self.p, "dsh", "deepseek-flash", "high")      # looking a rating up changes nothing it reads
        again = self.tr.route(5.0, self.priors, self.state, agents_in_play, tradeoff="save")
        self.assertEqual([r["rung"] for r in again["rows"] if r["agent"] != "deepseek"],
                         [r["rung"] for r in before["rows"] if r["agent"] != "deepseek"])
        self.assertEqual(self.state["offsets"], {})                  # and records nothing

    def test_a_dsh_outcome_is_still_not_learned_on_the_deepseek_rung(self):
        """The ability of the harness and of DeepSeek through Claude Code are different measurements: learning stays
        under each one's own key, so a dsh run never moves the rung the auto pick reads."""
        rec = {"route": {"b": 5.0}, "attempts": [{"agent": "dsh", "model": "deepseek-flash", "effort": "high",
                                                  "kind": "ok", "seconds": 1, "ae_usd": 0.01}]}
        with mock.patch.object(self.tr, "save_state"), mock.patch.object(learn, "state_lock"), \
                mock.patch.object(self.tr, "state_path", return_value=Path("unused")):
            learn.record_outcomes(self.p, rec, True)
        self.assertEqual(list(self.state["offsets"]), ["dsh:deepseek-flash:high"])
        self.assertNotIn("deepseek:deepseek-flash:high", self.state["offsets"])


if __name__ == "__main__":
    unittest.main()
