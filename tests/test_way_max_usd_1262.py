"""#1262: `ccx way --preset NAME --yes --max-usd USD` caps the whole pipeline from the start, as `ccx resume w-<id>
--max-usd` does later. Only fake CLIs run. The lineup with no Claude in it is run by test_way_guide_917 (with the cap)
and by the case below that gives its own lead and stages."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pipeline_run_917 import Base  # noqa: E402

SOURCE = "--max-usd on ccx way"


class TestWayMaxUsd(Base):
    def doc(self, wid):
        d = self.hub / "ccx" / "ways" / wid
        return json.loads((d / "pipeline.json").read_text(encoding="utf-8"))["progress"]

    def test_the_option_caps_the_whole_pipeline_and_the_resume_keeps_it(self):
        out = self.go("--max-usd", "0.001", "change x to 2", code=1)
        wid = out["pipeline"]
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "build"))
        self.assertIn("max_usd", out["why"])
        self.assertEqual(len(self.runs()), 1)                          # the plan ran, the build never started
        progress = self.doc(wid)
        self.assertEqual((progress["max_usd"], progress["max_usd_from"]), (0.001, SOURCE))
        r = self.ccx("resume", wid, "--yes", env=self.env)             # no --max-usd here: the cap it started with
        res = json.loads(r.stdout)
        self.assertFalse(res.get("ran"), res)
        self.assertIn("the cap it was started with is $0.001 (" + SOURCE + ")", res["why"])
        r = self.ccx("resume", wid, "--yes", "--max-usd", "5", env=self.env)
        self.assertEqual(json.loads(r.stdout)["state"], "done", r.stdout + r.stderr)

    def test_the_option_wins_over_the_config_and_zero_means_no_cap(self):
        self.conf("[run]\nmax_usd = 0.001\n")
        lead = {"CCX_LEAD": "claude"}                                   # an AI typed it: the person is told
        out = self.go("--max-usd", "0", "change x to 2", env=lead)      # the config would have stopped it
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertFalse(self.doc(out["pipeline"])["max_usd"])
        self.assertFalse(self.doc(out["pipeline"])["max_usd_from"])    # no cap, so no source to name
        out = self.go("--max-usd", "50", "change x to 3", env={**lead, "FAKE_WRITE_CODEX": f"{self.work / 'a.py'}=x = 3\n"})
        self.assertEqual(out["state"], "done", out.get("why"))
        progress = self.doc(out["pipeline"])
        self.assertEqual((progress["max_usd"], progress["max_usd_from"]), (50.0, SOURCE))
        told = (self.hub / "ccx" / "only-person" / "done.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x)["line"] for x in told], ["ccx way --max-usd 0", "ccx way --max-usd 50.0"])

    def test_from_inside_a_job_it_is_refused_before_anything_is_noted(self):
        self.conf("[run]\nmax_usd = 1\n")
        r = self.ccx("way", "--preset", "code", "--yes", "--max-usd", "50", "change x to 2", env={**self.env, "CCX_LEAD": "claude", "CCX_DEPTH": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("this AI is doing a job ccx gave it", r.stdout)               # it waits for the person instead
        self.assertFalse((self.hub / "ccx" / "only-person" / "done.jsonl").exists())
        self.assertEqual(self.runs(), [])

    def test_without_the_option_the_config_cap_is_used_and_said_so(self):
        self.conf("[run]\nmax_usd = 0.001\n")
        out = self.go("change x to 2", code=1)
        self.assertEqual(self.doc(out["pipeline"])["max_usd_from"], "[run] max_usd")      # as before

    def test_a_cap_that_is_not_a_plain_amount_is_refused_before_anything_starts(self):
        for given in ("-1", "nan", "inf", "-inf"):
            out = self.go(f"--max-usd={given}", "change x to 2", code=3)
            self.assertIn("--max-usd", out["error"], given)
            self.assertEqual(self.runs(), [], given)

    def test_a_config_cap_that_is_infinite_is_refused_too_but_only_when_it_would_be_used(self):
        self.conf("[run]\nmax_usd = inf\n")
        out = self.go("change x to 2", code=3)
        self.assertIn("max_usd", out["error"])
        self.assertEqual(self.runs(), [])
        out = self.go("--max-usd", "1", "change x to 2")                # its own cap is what counts
        self.assertEqual(out["state"], "done", out.get("why"))
        out = self.way("--preset", "code", "--dry-run", "change x to 2")      # a dry run never read [run] max_usd
        self.assertNotIn("max_usd", out)

    def test_a_dry_run_ignores_a_bad_config_cap_as_it_always_did(self):
        self.conf("[run]\nmax_usd = -1\n")
        out = self.way("--preset", "code", "--dry-run", "change x to 2")
        self.assertNotIn("max_usd", out)
        self.assertTrue(out["can_start"], out)
        self.way("--preset", "code", "change x to 2", code=3)           # without --dry-run it is refused, as before

    def test_a_lineup_without_claude_takes_the_cap_too(self):
        self.conf('[presets.cx]\nstages = [{ kind = "plan", use = "codex:gpt-6.1-sol:medium" }, '
                  '{ kind = "build", use = "codex:gpt-6.1-sol:medium" }, '
                  '{ kind = "review", use = "gemini:gemini-3-pro:medium" }]\n')
        out = self.way("--preset", "cx", "--max-usd", "3", "--dry-run", "change x to 2", lead="codex")
        self.assertEqual((out["max_usd"], out["max_usd_from"]), (3.0, SOURCE))
        self.assertEqual({s["who"].split(":")[0] for s in out["stages"]}, {"codex", "gemini"})

    def test_the_preview_without_yes_shows_the_cap_and_where_it_comes_from(self):
        out = self.way("--preset", "code", "--max-usd", "2", "change x to 2", code=1)
        self.assertFalse(out["ran"])
        self.assertEqual((out["max_usd"], out["max_usd_from"]), (2.0, SOURCE))
        self.assertIn("$2", out["next"])
        self.assertEqual(self.runs(), [])
        out = self.way("--preset", "code", "--max-usd", "2", "--dry-run", "change x to 2")
        self.assertEqual((out["max_usd"], out["max_usd_from"]), (2.0, SOURCE))
        self.conf("[run]\nmax_usd = 3\n")
        out = self.way("--preset", "code", "change x to 2", code=1)
        self.assertEqual((out["max_usd"], out["max_usd_from"]), (3.0, "[run] max_usd"))
        out = self.way("--preset", "code", "--max-usd", "0", "change x to 2", code=1)
        self.assertNotIn("max_usd", out)                               # no cap: nothing to show, as before

    def test_a_preview_that_says_nothing_of_a_cap_is_unchanged_without_one(self):
        out = self.way("--preset", "code", "--dry-run", "change x to 2")
        self.assertNotIn("max_usd", out)
        out = self.way("--preset", "code", "change x to 2", code=1)
        self.assertNotIn("max_usd", out)

    def test_it_goes_only_with_a_preset(self):
        for extra in (["--risk", "low"], ["--risk", "critical", "--yes"], ["--stats"], []):
            out = self.way("--max-usd", "1", *extra, "change x to 2", code=3)
            self.assertIn("--max-usd goes only with --preset", out["error"], extra)
        self.assertEqual(self.runs(), [])

    def test_help_says_it(self):
        r = self.ccx("way", "-h", env=self.env)
        text = " ".join(r.stdout.split())
        self.assertIn("--max-usd USD", text)
        self.assertIn("the whole pipeline", text)
        self.assertNotIn("The whole pipeline's cap is [run] max_usd.", text)       # it was the only way, before
