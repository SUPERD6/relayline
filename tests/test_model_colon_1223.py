"""#1223: a model name that holds a colon (`x:free`) reaches the CLI as written, and every place that reads an
`agent:model:effort` text cuts it by the same rule (ccx/rungs.py). Fake CLIs only; nothing real is started.

Cut by the old code: `plan._rung_spec` did `rung.split(":", 2)`, so `codex:vendor/x:free:medium` became model
`vendor/x` and effort `free:medium`; the CLI was started with `vendor/x`."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import allowlist, review_contract, roles  # noqa: E402
from ccx.plan import _rung_spec  # noqa: E402
from ccx.rungs import EFFORT_NAMES, model_of, split_rung, split_spec  # noqa: E402
from test_allowlist_enforce_1059 import QUIET, Base  # noqa: E402

NAME = "vendor/x:free"
ARGS = ("--from", "claude", "--to", "codex", "--mode", "read", *QUIET)


class TestRunModel(Base):
    def run_named(self, *extra, name=NAME, code=0):
        return self.j("run", *ARGS, "--model", name, *extra, "look at a.py", code=code)

    def test_with_effort_the_name_reaches_the_cli_as_written(self):
        self.run_named("--effort", "medium", "--no-escalate")
        self.assertEqual(self.models("codex"), [NAME])

    def test_without_effort_the_name_reaches_the_cli_as_written(self):
        self.run_named("--no-escalate")
        self.assertEqual(self.models("codex"), [NAME])

    def test_the_name_with_escalation_left_on(self):
        self.run_named("--effort", "high")
        self.assertEqual(set(self.models("codex")), {NAME})

    def test_dry_run_and_the_started_run_say_the_same(self):
        dry = self.j("run", *ARGS, "--model", NAME, "--effort", "high", "--dry-run", "x")
        self.assertEqual(dry["first_rung"], f"codex:{NAME}:high")
        self.run_named("--effort", "high", "--no-escalate")
        self.assertEqual(self.models("codex"), [NAME])

    def test_a_plain_name_is_unchanged(self):
        self.run_named("--effort", "medium", "--no-escalate", name="gpt-6.1-sol")
        self.assertEqual(self.models("codex"), ["gpt-6.1-sol"])
        dry = self.j("run", *ARGS, "--model", "gpt-6.1-sol", "--effort", "medium", "--dry-run", "x")
        self.assertEqual(dry["first_rung"], "codex:gpt-6.1-sol:medium")

    def test_resume_of_a_run_cut_off_early_keeps_the_name(self):
        rid = "20261216-000001-early"
        d = self.hub / "ccx" / "runs" / rid
        d.mkdir(parents=True)
        (d / "brief.md").write_text("look at a.py", encoding="utf-8")
        (d / "run.json").write_text(json.dumps({
            "run_id": rid, "to": "codex", "caller": "claude", "tier": "rung", "mode": "read", "cwd": str(self.work),
            "attempts": [], "state": "running", "ok": False, "session_id": "th-killed",
            "first_rung": f"codex:{NAME}:low", "review_mode": "off", "ts": 1}), encoding="utf-8")
        self.j("resume", rid, "go on")
        self.assertEqual(self.models("codex"), [NAME])


class TestAllowedModelsNeverLooser(Base):
    """security.allowed_models: the new cut may only refuse more. Before, `x:free` was cut to `x` and passed a list
    that held `x`; now it is judged as `x:free`."""

    def started_nothing(self, code, *args):
        out = self.refused_run(*args, code=code)
        self.assertEqual(self.started(), [])
        return out

    def test_x_free_is_not_let_in_by_a_list_that_holds_only_x(self):
        self.allow("codex:vendor/x")
        out = self.started_nothing(3, *ARGS, "--model", NAME, "--effort", "medium", "look at a.py")
        self.assert_says_why(out["error"], NAME, ["vendor/x"], step="--model")

    def test_x_is_not_let_in_by_a_list_that_holds_only_x_free(self):
        self.allow(f"codex:{NAME}")
        self.started_nothing(3, *ARGS, "--model", "vendor/x", "--effort", "medium", "look at a.py")

    def test_the_listed_colon_name_runs(self):
        self.allow(f"codex:{NAME}")
        self.j("run", *ARGS, "--model", NAME, "--effort", "medium", "--no-escalate", "look at a.py")
        self.assertEqual(self.models("codex"), [NAME])

    def test_entries_that_were_refused_stay_refused(self):
        for entry, why in (("codex:a:high", "does not limit effort"), ("codex:a:", "does not limit effort"),
                           ("codex::a", "does not limit effort"), ("codex:", "no model"), (":a", "no agent"),
                           ("codex", "must be agent:model")):
            with self.assertRaises(ValueError, msg=entry) as cm:
                allowlist.parse_entry(entry)
            self.assertIn(why, str(cm.exception), entry)

    def test_entry_and_judgement_compare_the_whole_name(self):
        self.assertEqual(allowlist.parse_entry("codex:vendor/x:free"), ("codex", "vendor/x:free"))
        cfg = {"security": {"allowed_models": ["codex:vendor/x"]}}
        self.assertTrue(allowlist.verdict(cfg, "codex", "vendor/x")["allowed"])
        self.assertFalse(allowlist.verdict(cfg, "codex", "vendor/x:free")["allowed"])
        cfg = {"security": {"allowed_models": ["codex:vendor/x:free"]}}
        self.assertFalse(allowlist.verdict(cfg, "codex", "vendor/x")["allowed"])
        self.assertTrue(allowlist.verdict(cfg, "codex", "vendor/x:free")["allowed"])


class TestOneRuleEverywhere(unittest.TestCase):
    def test_split_rung_takes_the_effort_from_the_end(self):
        self.assertEqual(split_rung("codex:vendor/x:free:medium"), ("codex", "vendor/x:free", "medium"))
        self.assertEqual(split_rung("codex:gpt-6.1-sol:high"), ("codex", "gpt-6.1-sol", "high"))
        self.assertEqual(split_rung("claude::low"), ("claude", "", "low"))
        for bad in ("codex", "codex:x"):
            with self.assertRaises(ValueError):
                split_rung(bad)

    def test_split_spec_reads_an_effort_only_when_it_is_a_known_one(self):
        self.assertEqual(split_spec("codex:vendor/x:free"), ("codex", "vendor/x:free", None))
        self.assertEqual(split_spec("codex:vendor/x:free:high"), ("codex", "vendor/x:free", "high"))
        self.assertEqual(split_spec("claude:opus:high"), ("claude", "opus", "high"))
        self.assertEqual(split_spec("claude:opus"), ("claude", "opus", None))
        self.assertEqual(split_spec("claude::high"), ("claude", "", "high"))
        self.assertEqual(split_spec("claude"), ("claude", "", None))

    def test_model_of_a_recorded_rung(self):
        self.assertEqual(model_of("codex:vendor/x:free:low"), "vendor/x:free")
        self.assertEqual(model_of("codex:gpt-6.1-sol:low"), "gpt-6.1-sol")
        self.assertEqual(model_of("codex:gpt-6.1-sol"), "gpt-6.1-sol")
        self.assertEqual(model_of("codex"), "")

    def test_the_plan_makes_the_spec_of_the_whole_name(self):
        spec = _rung_spec(f"codex:{NAME}:medium")
        self.assertEqual((spec["model"], spec["effort"], spec["rung"]), (NAME, "medium", f"codex:{NAME}:medium"))
        spec = _rung_spec("codex:gpt-6.1-sol:low")
        self.assertEqual((spec["model"], spec["effort"], spec["lean"]), ("gpt-6.1-sol", "low", True))

    def test_roles_assignment(self):
        cfg = {}
        self.assertEqual(roles.parse(f"codex:{NAME}:high", cfg),
                         {"agent": "codex", "model": NAME, "effort": "high"})
        self.assertEqual(roles.parse("codex:gpt-6.1-sol:high", cfg),
                         {"agent": "codex", "model": "gpt-6.1-sol", "effort": "high"})
        self.assertEqual(roles.parse("other:auto", cfg), {"agent": "other", "model": "auto", "effort": "auto"})
        with self.assertRaisesRegex(ValueError, "unknown role effort 'huge'"):      # as before
            roles.parse("codex:x:huge", cfg)
        with self.assertRaisesRegex(ValueError, "must be agent:model:effort"):
            roles.parse("codex", cfg)

    def test_the_review_pin(self):
        cands = [("codex", "m", "low")]
        self.assertEqual(review_contract.reviewer(cands, {"tests_model": f"codex:{NAME}:high"}),
                         ("codex", NAME, "high"))
        self.assertEqual(review_contract.reviewer(cands, {"tests_model": f"codex:{NAME}"}), ("codex", NAME, "low"))
        self.assertEqual(review_contract.reviewer(cands, {"tests_model": "codex:gpt-6.1-sol:high"}),
                         ("codex", "gpt-6.1-sol", "high"))

    def test_the_review_pin_with_an_effort_name_inside_the_model(self):
        cands = [("codex", "m", "low")]
        with self.assertRaisesRegex(ValueError, "write the effort again"):
            review_contract.reviewer(cands, {"tests_model": "claude:sonnet:low:extra"})
        self.assertEqual(review_contract.reviewer(cands, {"tests_model": "codex:x:high:medium"}),
                         ("codex", "x:high", "medium"))
        self.assertEqual(review_contract.reviewer(cands, {"tests_model": "codex:x:free:medium"}),
                         ("codex", "x:free", "medium"))

    def test_the_lead_of_the_routing_skill(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "task-routing" / "scripts"))
        import task_routing as tr
        self.assertEqual(tr._lead_parts(f"codex:{NAME}:high"), ("codex", NAME, "high"))
        self.assertEqual(tr._lead_parts("claude:opus:high"), ("claude", "opus", "high"))
        with self.assertRaises(ValueError):
            tr._lead_parts("claude")

    def test_the_skill_reads_a_lead_as_split_spec_does(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "task-routing" / "scripts"))
        import task_routing as tr
        self.assertEqual(tr.EFFORT_NAMES, EFFORT_NAMES)       # two copies (the script runs alone): same names
        self.assertEqual(tr._lead_parts("codex:vendor/x:free:high"), split_spec("codex:vendor/x:free:high"))
        with self.assertRaises(ValueError):                   # no known effort at the end: split_spec has no effort
            tr._lead_parts("codex:vendor/x:free")
        self.assertIsNone(split_spec("codex:vendor/x:free")[2])

    def test_roles_refuses_an_empty_part_inside_the_model(self):
        for bad in ("codex:x::high", "codex::x:high", "codex:x:free::high"):
            with self.assertRaisesRegex(ValueError, "must be agent:model:effort", msg=bad):
                roles.parse(bad, {})

    def test_the_first_rung_is_not_cut_again(self):
        import tempfile
        from ccx.config import Paths, load_config
        from ccx.delegate import Request
        from ccx.plan import _plan
        with tempfile.TemporaryDirectory() as d:
            p = Paths(Path(d))
            req = Request(to="codex", brief="x", mode="read", cwd=Path(d), caller="claude", model="vendor/x",
                          effort="a:b")
            first = _plan(req, p, load_config(p), 0)[0]
        self.assertEqual((first["model"], first["effort"]), ("vendor/x", "a:b"))


if __name__ == "__main__":
    unittest.main()
