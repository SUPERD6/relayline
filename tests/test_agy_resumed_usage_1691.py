"""#1691: the `result` of a resumed Antigravity conversation counts its tokens from the start. An attempt that goes
on in one is recorded with what its own process used: the sum of its steps. Fakes only; the first numbers are real."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import learn  # noqa: E402
from ccx.agents import antigravity  # noqa: E402
from test_antigravity import AgyEnv  # noqa: E402
from test_ccx import FAKES  # noqa: E402

PRICED = "gemini-4-argon"
KEYS = ("input_tokens", "cached_input_tokens", "output_tokens")
ONE = (3000, 6000, 300)            # what each process of the fake uses


def of(usage):
    return tuple(usage[k] for k in KEYS)


def step(fresh, cached, out):
    return json.dumps({"event": "step_update", "step_update": {
        "conversation_id": "c1", "step_type": "agent_response", "state": "DONE", "text_delta": "x",
        "usage": {"input_tokens": fresh, "cache_read_tokens": cached, "output_tokens": out}}})


def result(fresh, cached, out):
    return json.dumps({"event": "result", "result": {
        "conversation_id": "c1", "status": "SUCCESS", "response": "", "structured_output": {"status": "done"},
        "usage": {"input_tokens": fresh, "cache_read_tokens": cached, "output_tokens": out}}})


class TestParse(unittest.TestCase):
    def test_the_steps_of_this_process_are_kept_beside_the_conversation_s_total(self):
        out = antigravity.parse_antigravity("\n".join(
            (step(12000, 100000, 7000), step(100, 58106, 31), result(56517, 336549, 16505))), "", 0)
        self.assertEqual((of(out.usage), of(out.own_usage)), ((56517, 336549, 16505), (12100, 158106, 7031)))

    def test_without_counts_in_the_steps_nothing_is_known_of_this_process(self):
        out = antigravity.parse_antigravity(result(5, 6, 7), "", 0)
        self.assertEqual((of(out.usage), of(out.own_usage)), ((5, 6, 7), (0, 0, 0)))

    def test_an_error_without_a_total_gives_what_the_steps_added_up_to(self):
        for own in (step(3, 2, 1), step(3, 2, 1) + "\n" + result(0, 0, 0)):
            out = antigravity.parse_antigravity(own, "", 1)
            self.assertEqual((of(out.usage), of(out.own_usage)), ((3, 2, 1), (3, 2, 1)))


class TestFake(unittest.TestCase):
    def test_a_new_conversation_is_not_taken_for_an_old_one_whose_process_had_the_same_id(self):
        go = ("import os, runpy, sys; os.getpid = lambda: 7; sys.argv = sys.argv[1:]; sys.path.insert(0, os.path.dirname(sys.argv[0])); "
              "runpy.run_path(sys.argv[0], run_name='__main__')")
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "FAKE_LOG": str(Path(d) / "log")}
            (schema := Path(d) / "schema.json").write_text('{"type": "object"}', encoding="utf-8")
            said = json.dumps({"event": "user", "message": {"content": "do it"}}) + "\n"
            for _ in range(2):
                r = subprocess.run([sys.executable, "-c", go, str(FAKES / "fake_antigravity.py"), "--input-format", "stream-json",
                                    "--output-format", "stream-json", "--json-schema", str(schema)], cwd=d, env=env, input=said,
                                   capture_output=True, text=True, encoding="utf-8", timeout=60)
                out = antigravity.parse_antigravity(r.stdout, r.stderr, r.returncode)
                self.assertEqual(of(out.usage), ONE, r.stdout + r.stderr)


class TestRuns(AgyEnv):
    def record(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))

    def test_each_resume_counts_only_itself(self):
        out, rec = self.delegate()
        self.assertEqual(of(rec["attempts"][0]["usage"]), ONE)
        for _ in range(2):
            r = self.ccx("resume", out["run_id"], "one more thing")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = json.loads(r.stdout)
            again = self.record(out["run_id"])
            self.assertEqual(again["attempts"][0]["session_id"], rec["session_id"])
            self.assertEqual(of(again["attempts"][0]["usage"]), ONE)

    def test_a_resumed_round_that_gave_only_the_total_is_not_booked_with_it(self):
        out, _ = self.delegate()
        for error in ("internal error", "RESOURCE_EXHAUSTED (code 429): quota exceeded"):
            with self.subTest(error):
                r = self.ccx("resume", out["run_id"], "one more thing",
                             env={"FAKE_STATUS_ANTIGRAVITY": "silent_total", "FAKE_AGY_ERROR": error})
                self.assertTrue(r.stdout, r.stderr)
                a = self.record(json.loads(r.stdout)["run_id"])["attempts"][0]
                self.assertEqual(a["usage"], {})                    # nothing known of its own, not 0 (#1564)
                self.assertTrue(learn.cost_unknown(a), a)
        _, rec = self.delegate(status="silent_total", code=2)
        self.assertEqual(of(rec["attempts"][0]["usage"]), ONE)          # a first run: the total is its own

    def fix_round(self, *args):
        """Antigravity writes, Claude's review finds a problem, Antigravity fixes it in the same conversation."""
        r = self.ccx("run", "--from", "user", "--to", "antigravity", "--model", PRICED, "--mode", "write",
                     "--no-worktree", "--reviewer", "claude:haiku:low", "--no-fallback", "--no-ab", *args,
                     "make agy.txt", env={"FAKE_REVIEW": "issues,pass,issues,pass",
                                          "CCX_CLAUDE_BIN": str(FAKES / "fake_claude.py")})
        return json.loads(r.stdout), r

    def test_a_fix_round_does_not_count_the_first_run_again_nor_reach_the_cap_early(self):
        out, r = self.fix_round()
        rec = self.record(out["run_id"])
        self.assertTrue(rec["review_round"], r.stdout + r.stderr)
        self.assertEqual(of(rec["attempts"][0]["usage"]), ONE)
        first = self.record(rec["resumed_from"])
        once = first["attempts"][0]["ae_usd"]
        self.assertTrue(once)
        self.assertAlmostEqual(rec["attempts"][0]["ae_usd"], once)
        # so a cap that two rounds and the first review stay under is not reached after the second round
        (self.work / "agy.txt").unlink()
        out, r = self.fix_round("--max-usd", f"{2.5 * once + first['review']['usd']:.6f}")
        rec = self.record(out["run_id"])
        self.assertTrue(rec["review_round"], r.stdout + r.stderr)
        self.assertNotIn("max_usd", rec)
        self.assertEqual(rec["review"]["verdict"], "pass")


if __name__ == "__main__":
    unittest.main()
