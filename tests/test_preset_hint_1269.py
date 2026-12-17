"""#1269: the session start (`ccx mem delta`) says which lineups the person set up, so "照我的阵容做" finds them;
nothing for someone with none, nothing for the built-in ones, and a lineup written wrong is left out without an error."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import pipeline  # noqa: E402
from test_ccx import Env  # noqa: E402

GOOD = """[presets.mine]
stages = [{ kind = "plan", use = "claude:opus:high" }, { kind = "build", use = "codex:gpt-6.1-sol:medium" }]
"""
BROKEN = """[presets.broken]
stages = [{ kind = "review", use = "claude:sonnet:medium" }]
"""
OVERRIDE = """[presets.code]
stages = [{ kind = "build", use = "codex:gpt-6.1-sol:medium" }]
"""


class StartHint(Env):
    def conf(self, text):
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def start(self, agent):
        r = self.ccx("mem", "delta", "--as", agent, "--peek", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout

    def test_none_set_up_not_a_word(self):
        for agent in ("claude", "codex"):
            out = self.start(agent)
            self.assertNotIn("--preset", out)
            self.assertNotIn("lineup", out)
            self.assertNotIn("阵容", out)

    def test_own_lineups_are_named_with_the_command(self):
        self.conf(GOOD + OVERRIDE)
        for agent in ("claude", "codex"):
            out = self.start(agent)
            self.assertIn("ccx way --preset", out)
            self.assertIn("mine", out)
            self.assertIn("--dry-run", out)
            line = next(x for x in out.splitlines() if "--preset" in x)
            self.assertNotIn("code", line.split("(", 1)[1].split(")", 1)[0])     # a built-in name is not theirs

    def test_one_written_wrong_is_left_out_quietly(self):
        self.conf(BROKEN)
        for agent in ("claude", "codex"):
            out = self.start(agent)
            self.assertNotIn("--preset", out)
            self.assertNotIn("broken", out)
        self.conf(GOOD + BROKEN)
        out = self.start("claude")
        line = next(x for x in out.splitlines() if "--preset" in x)
        self.assertIn("mine", line)
        self.assertNotIn("broken", line)

    def test_a_settings_file_that_is_not_toml_breaks_nothing(self):
        self.conf("[presets.mine\nstages = ")
        for agent in ("claude", "codex"):
            self.assertNotIn("--preset", self.start(agent))


class OwnPresets(unittest.TestCase):
    def test_what_counts(self):
        import tomllib
        cfg = tomllib.loads(GOOD + BROKEN)
        cfg["presets"]["code"] = {"stages": [{"kind": "build"}]}
        self.assertEqual(pipeline.own_presets(cfg), ["mine"])
        self.assertEqual(pipeline.own_presets({}), [])
        self.assertEqual(pipeline.own_presets({"presets": "x"}), [])


if __name__ == "__main__":
    unittest.main()
