"""#1060: `--max-usd` only counts attempts whose price is known. A model with no price is run as before (not stopped),
but the preview and the receipt say that the cap holds only for the known part. Fake CLIs only."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_ccx import Env  # noqa: E402

LOW = "0.0000001"
UNPRICED = "mystery-model-x"
KEY = "max_usd_unpriced"


class Base(Env):
    def setUp(self):
        super().setUp()
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def go(self, model, *extra):
        env = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": "pass"}
        r = self.ccx("run", "--to", "codex", "--model", model, "--effort", "low", "--mode", "write",
                     "--no-fallback", *extra, "change x to 2 in a.py", env=env)
        self.assertIn(r.returncode, (0, 1, 2), r.stderr)
        return json.loads(r.stdout)

    def reviews(self):
        return [c for c in self.calls() if c["agent"] == "claude" and "[ccx review" in c["prompt"]]


class TestReceipt(Base):
    def test_unpriced_model_runs_the_review_and_says_the_cap_is_partial(self):
        out = self.go(UNPRICED, "--review", "on", "--max-usd", LOW)
        self.assertEqual(len(self.reviews()), 1)                    # behaviour unchanged: the review still runs
        self.assertNotIn("max_usd", out)                            # the cap did not stop anything
        m = out[KEY]
        self.assertEqual((m["unknown_attempts"], m["cap"]), (1, float(LOW)))
        self.assertIn("known_usd", m)
        self.assertIn("费用未知", m["note"])
        self.assertIn("cost unknown", m["note"])
        self.assertIn("cost unknown", out["recap"])

    def test_priced_model_has_no_marker_and_the_cap_still_stops(self):
        out = self.go("gpt-6-luna", "--review", "on", "--max-usd", LOW)
        self.assertEqual(self.reviews(), [])
        self.assertEqual(out["max_usd"]["stopped_before"], "review")
        self.assertNotIn(KEY, out)
        self.assertNotIn("cost unknown", out["recap"])

    def test_no_cap_no_marker(self):
        out = self.go(UNPRICED, "--review", "on")
        self.assertNotIn(KEY, out)
        self.assertNotIn("cost unknown", out["recap"])

    def test_priced_with_a_roomy_cap_has_no_marker(self):
        out = self.go("gpt-6-luna", "--review", "on", "--max-usd", "50")
        self.assertNotIn(KEY, out)
        self.assertNotIn("max_usd", out)


class TestDryRun(Base):
    def dry(self, model, *extra):
        r = self.ccx("run", "--dry-run", "--to", "codex", "--model", model, "--effort", "low", "--mode", "write",
                     *extra, "change x to 2 in a.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r, json.JSONDecoder().raw_decode(r.stdout.lstrip())[0]

    def test_preview_flags_an_unpriced_model_under_a_cap(self):
        r, out = self.dry(UNPRICED, "--max-usd", LOW)
        m = out[KEY]
        self.assertIn(UNPRICED, " ".join(m["unpriced"]))
        self.assertIn("cost unknown", m["note"])
        self.assertTrue(out["dry_run"])

    def test_preview_without_cap_or_with_priced_model_is_unchanged(self):
        self.assertNotIn(KEY, self.dry(UNPRICED)[1])
        self.assertNotIn(KEY, self.dry("gpt-6-luna", "--max-usd", LOW)[1])


class TestPrice(unittest.TestCase):
    def test_gpt_6_3_astra_is_priced_by_name(self):
        import tomllib
        pri = tomllib.loads((Path(__file__).resolve().parent.parent / "skills" / "task-routing" / "data"
                             / "priors.toml").read_text(encoding="utf-8"))
        self.assertEqual(pri["prices"][pri["model_prices"]["gpt-6.3-astra"]],
                         {"input": 8.0, "cached": 0.4, "output": 40.0})


if __name__ == "__main__":
    unittest.main()
