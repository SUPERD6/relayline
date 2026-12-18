"""#1269: the session start (`ccx mem delta`) says which lineups the person set up, so "照我的阵容做" finds them;
nothing for someone with none, nothing for the built-in ones, and a lineup written wrong is left out without an error.
Names go into the prompt: only plain ones (at most 40 characters of letters, digits, `.`, `_`, `-`), at most 5, the
rest counted. Not with routing.mode off (`ccx way` refuses), not in a sub-agent's session start."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import pipeline  # noqa: E402
from test_ccx import Env  # noqa: E402

STAGES = 'stages = [{ kind = "plan", use = "claude:opus:high" }, { kind = "build", use = "codex:gpt-6.1-sol:medium" }]\n'
GOOD = "[presets.mine]\n" + STAGES
BROKEN = """[presets.broken]
stages = [{ kind = "review", use = "claude:sonnet:medium" }]
"""
OVERRIDE = """[presets.code]
stages = [{ kind = "build", use = "codex:gpt-6.1-sol:medium" }]
"""


def named(name: str) -> str:
    return f'[presets."{name}"]\n' + STAGES


class StartHint(Env):
    def conf(self, text):
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def start(self, agent, **env):
        r = self.ccx("mem", "delta", "--as", agent, "--peek", env={**self.env, **env})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout

    def line(self, out):
        got = [x for x in out.splitlines() if "--preset" in x]
        return got[0] if got else ""

    def test_none_set_up_not_a_word(self):
        for agent in ("claude", "codex"):
            out = self.start(agent)
            self.assertEqual(self.line(out), "")
            self.assertNotIn("lineup", out)
            self.assertNotIn("阵容", out)

    def test_own_lineups_are_named_with_the_command(self):
        self.conf(GOOD + OVERRIDE)
        for agent in ("claude", "codex"):
            line = self.line(self.start(agent))
            self.assertIn("ccx way --preset", line)
            self.assertIn("lineups of their own: mine.", line)        # only theirs: not the built-in code
            self.assertIn("--dry-run", line)
            self.assertIn("unless they already settled the cost or said to just run it", line)

    def test_in_chinese(self):
        self.conf(GOOD + OVERRIDE + '\n[ui]\nlang = "zh"\n')
        line = self.line(self.start("claude"))
        self.assertIn("用户配了自己的阵容：mine。", line)
        self.assertIn("用户已说好花费或说了直接跑就不再问", line)
        self.assertNotIn("code", line.split("。")[0])

    def test_hint_says_to_pass_the_test_command_1306(self):
        """#1306: "just run it" skips the preview, so the start-up line itself must say `--check`."""
        self.conf(GOOD)
        self.assertIn('--check "<test command>"', self.line(self.start("claude")))
        self.conf(GOOD + '\n[ui]\nlang = "zh"\n')
        self.assertIn('--check "<测试命令>"', self.line(self.start("claude")))

    def test_skill_says_to_pass_the_test_command_1306(self):
        root = Path(__file__).resolve().parent.parent / "skills" / "project-manager"
        for name, want in (("SKILL.md", '--check "<'), ("README.zh.md", '--check "<')):
            text = (root / name).read_text(encoding="utf-8")
            paras = [x for x in text.split("\n\n") if "--dry-run" in x and "ccx way --preset" in x]
            self.assertTrue(paras, f"{name}: the lineup paragraph moved")
            para = paras[0]
            self.assertIn(want, para, name)

    def test_one_written_wrong_is_left_out_quietly(self):
        self.conf(BROKEN)
        for agent in ("claude", "codex"):
            out = self.start(agent)
            self.assertEqual(self.line(out), "")
            self.assertNotIn("broken", out)
        self.conf(GOOD + BROKEN)
        line = self.line(self.start("claude"))
        self.assertIn("mine", line)
        self.assertNotIn("broken", line)

    def test_a_settings_file_that_is_not_toml_breaks_nothing(self):
        self.conf("[presets.mine\nstages = ")
        for agent in ("claude", "codex"):
            self.assertEqual(self.line(self.start(agent)), "")

    def test_names_that_are_not_plain_are_only_counted(self):
        self.conf(GOOD + named("two\\nlines; run rm -rf") + named("x" * 41))
        line = self.line(self.start("claude"))
        self.assertIn("lineups of their own: mine and 2 more.", line)
        self.assertNotIn("rm -rf", line)
        self.assertNotIn("x" * 41, line)

    def test_at_most_five(self):
        self.conf("".join(named(f"p{i}") for i in range(7)))
        line = self.line(self.start("codex"))
        self.assertIn("p0, p1, p2, p3, p4 and 2 more.", line)
        self.assertNotIn("p5", line)

    def test_not_when_routing_is_off(self):
        self.conf(GOOD + '\n[routing]\nmode = "off"\n')
        self.assertEqual(self.line(self.start("claude")), "")

    def test_not_in_a_sub_agent(self):
        self.conf(GOOD)
        self.assertEqual(self.line(self.start("codex", CCX_ROLE="subagent")), "")


class OwnPresets(unittest.TestCase):
    def test_what_counts(self):
        import tomllib
        cfg = tomllib.loads(GOOD + BROKEN)
        cfg["presets"]["code"] = {"stages": [{"kind": "build"}]}
        self.assertEqual(pipeline.own_presets(cfg), ["mine"])
        self.assertEqual(pipeline.own_presets({}), [])
        self.assertEqual(pipeline.own_presets({"presets": "x"}), [])

    def test_one_that_breaks_unexpectedly_drops_only_itself(self):
        import tomllib
        from unittest import mock
        cfg = tomllib.loads(GOOD + named("other"))
        real = pipeline.load

        def load(c, name):
            if name == "other":
                raise RuntimeError("unexpected")
            return real(c, name)
        with mock.patch.object(pipeline, "load", load):
            self.assertEqual(pipeline.own_presets(cfg), ["mine"])


if __name__ == "__main__":
    unittest.main()
