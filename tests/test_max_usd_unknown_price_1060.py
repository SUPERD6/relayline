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
        self.assertIn("\u8d39\u7528\u672a\u77e5", m["note"])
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


class TestScope(Base):
    def go2(self, model, *extra, env=None, review_seq="pass"):
        e = {"FAKE_WRITE": f"{self.work / 'a.py'}=x = 2\n", "FAKE_REVIEW": review_seq, **(env or {})}
        r = self.ccx("run", "--to", "codex", "--model", model, "--effort", "low", "--mode", "write",
                     "--no-fallback", *extra, "change x to 2 in a.py", env=e)
        return json.loads(r.stdout)

    def test_attempt_without_usage_is_not_unpriced(self):
        # P2-1: an attempt that never started (no `started_at`) and reported no usage is not "the model has no
        # price" (#1124: one that ran and reported none is, tests/test_unpriced_one_rule_1124.py). The fakes always
        # report a usage block, so the record is built by hand
        from ccx.delegate import unpriced_cap
        rec = {"max_usd_cap": 1.0, "attempts": [{"usage": None, "ae_usd": None}, {"usage": {}, "ae_usd": None},
                                                {"usage": {"output_tokens": 5}, "ae_usd": 0.1}]}
        self.assertIsNone(unpriced_cap(rec))
        rec["attempts"].append({"usage": {"output_tokens": 5}, "ae_usd": None})      # used tokens, no price
        self.assertEqual(unpriced_cap(rec)["unknown_attempts"], 1)

    def test_all_zero_usage_is_not_unpriced(self):
        from ccx.delegate import unpriced_cap
        zero = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
        self.assertIsNone(unpriced_cap({"max_usd_cap": 1.0, "attempts": [{"usage": zero, "ae_usd": None}]}))
        self.assertEqual(unpriced_cap({"max_usd_cap": 1.0, "attempts": [
            {"usage": {**zero, "output_tokens": 3}, "ae_usd": None}]})["unknown_attempts"], 1)

    def test_priced_model_refused_for_quota_has_no_marker_end_to_end(self):
        # a control: it passed before the fix too (the fake's quota attempt reports zero usage and a price of 0)
        out = self.go2("gpt-6-luna", "--review", "off", "--max-usd", "50", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertFalse(out["ok"], out)
        self.assertNotIn(KEY, out)

    def test_one_line_view_keeps_the_marker(self):
        # P2-2: a clean, checked run is cut to one line; the marker must survive it
        (self.work / "test_a.py").write_text("import a\n\n\ndef test_x():\n    assert a.x == 2\n", encoding="utf-8")
        out = self.go2(UNPRICED, "--check", f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_a.py',
                       "--max-usd", LOW, env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
        self.assertEqual(out.get("view"), "line", out)
        self.assertEqual(out[KEY]["unknown_attempts"], 1)

    def test_fix_round_counts_the_whole_chain(self):
        # P2-3: known_usd is what the cap compared (chain before + this run); the earlier round's unknown is counted
        out = self.go2(UNPRICED, "--review", "on", "--max-usd", "50", review_seq="issues,pass")
        self.assertIn("fixed_after_review_of", out, out)
        m = out[KEY]
        self.assertEqual(m["unknown_attempts"], 2, m)                # the first build and the fix round's build
        self.assertAlmostEqual(m["known_usd"], out["cost_chain"]["ae_usd"], delta=3e-4)   # reviews' usd are rounded to 4 places
        self.assertGreater(m["known_usd"], 0)                        # the priced reviews are in it

    def test_unpriced_reviewer_is_counted(self):
        from ccx.delegate import unpriced_cap
        rec = {"max_usd_cap": 1.0, "attempts": [{"usage": {"output_tokens": 5}, "ae_usd": 0.2}],
               "review": {"usd": 0.1, "usd_unknown": 1}}
        m = unpriced_cap(rec)
        self.assertEqual((m["unknown_attempts"], m["known_usd"]), (1, 0.3))
        rec["max_usd_chain"] = [0.5, 2]                              # earlier rounds of the chain
        m = unpriced_cap(rec)
        self.assertEqual((m["unknown_attempts"], m["known_usd"]), (3, 0.8))
        self.assertIsNone(unpriced_cap({**rec, "max_usd_cap": None}))
        self.assertIsNone(unpriced_cap({"max_usd_cap": 1.0, "attempts": [{"usage": {}, "ae_usd": None}]}))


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
        self.assertIn("may", m["note"])
        self.assertNotIn("None", " ".join(m["unpriced"]))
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
