"""#841: a model this account can't use and the price table does not rate is reported, never swapped for another.
Fake CLIs only; never a real claude/codex."""
import json
import unittest

from test_adapters import AdapterEnv

from ccx import learn
from ccx.config import Paths

UNRATED = "gpt-9-nope"
ENV = {"FAKE_UNSUPPORTED": UNRATED}


class TestUnratedModel(AdapterEnv):
    def ledger_rungs(self):
        lines = (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        return {r for x in map(json.loads, lines) for r in x.get("rungs") or []}

    def refused(self, *args):
        """One `ccx run` that must end in the refusal: exit 2, one attempt, on the model asked for."""
        out = self.j("run", "--from", "claude", "--to", "codex", *args, "--mode", "read", "--review", "off",
                     "--new", "x", env=ENV, code=2)
        rec = self.rec(out["run_id"])
        self.assertEqual((out["ok"], out["status"], out["kind"]), (False, "error", "model"))
        self.assertEqual([a["model"] for a in rec["attempts"]], [UNRATED])
        self.assertIsNone(rec["attempts"][0]["substituted_for"])
        self.assertNotIn("substituted_for", out)
        for text in (out["summary"], out["hint"]):
            self.assertIn(f"codex:{UNRATED} is not available on this account", text)
            self.assertIn("did not swap in another model", text)
            self.assertIn("--model", text)
            self.assertIn("gpt-6-luna, gpt-6.3-astra, gpt-6.1-sol, gpt-6-astra", text)
        self.assertIn("CLI said: unsupported model", out["hint"])             # the CLI's own reason is kept
        self.assertNotIn("(model)", out["recap"])
        return out

    def test_named_model_is_refused_every_time(self):
        for _ in range(2):                  # the second run already knows the model is unavailable: still no swap
            self.refused("--model", UNRATED, "--effort", "medium")
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.ledger_rungs(), {f"codex:{UNRATED}:medium"})

    def test_tier_model_from_a_user_override_is_refused(self):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[tiers.T2]\ncodex = {{ model = "{UNRATED}", effort = "medium" }}\n', encoding="utf-8")
        self.refused("--tier", "T2")
        self.assertEqual(len(self.calls()), 1)              # and no climb to T3 either
        self.assertEqual(self.ledger_rungs(), {f"codex:{UNRATED}:medium"})

    def test_substitute_only_for_rated_models(self):
        self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--mode", "read", "--review", "off", "x")
        p = Paths(self.hub)
        for model, effort in (("gpt-6.2-sol", "medium"), ("gpt-6.2-astra", "high"), ("typo", "high")):
            self.assertIsNone(learn.substitute(p, "codex", model, effort), model)
            self.assertIn("did not swap", learn.unrated_refusal(p, "codex", model))
        self.assertIsNone(learn.unrated_refusal(p, "codex", "gpt-6.1-sol"))
        self.assertEqual(learn.substitute(p, "codex", "gpt-6.1-sol", "medium"), ("gpt-6-astra", "xhigh"))
        self.assertNotEqual(learn.substitute(p, "codex", "gpt-6-luna", "low")[0], "gpt-6-luna")
        # no rung at all under the agent's name (dsh's models are rated as `deepseek`): nothing is claimed
        for model in ("deepseek-flash", "whatever"):
            self.assertIsNone(learn.unrated_refusal(p, "dsh", model), model)
        # the CLI's words: left out when it gave none, cut when long
        self.assertNotIn("CLI said", learn.unrated_refusal(p, "codex", "typo", None))
        self.assertNotIn("None", learn.unrated_refusal(p, "codex", "typo", None))
        long = learn.unrated_refusal(p, "codex", "typo", "e" * 400 + "TAIL")
        self.assertTrue(long.endswith("CLI said: " + "e" * 400))


if __name__ == "__main__":
    unittest.main()
