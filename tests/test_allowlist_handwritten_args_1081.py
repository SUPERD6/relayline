"""#1081: security.allowed_models also reads the model arguments written by hand into `[permissions].<cli>.<mode>` and
`[providers].<name>.args`. Those arguments are appended to the command line after the model ccx judged, so a
`--model X` there could start a model the list does not allow. Fake CLIs only. Where the list limits the agent and a
model argument outside it is found, the run is not started and the reason names the setting; with no list, or an agent
the list does not limit, nothing is read and nothing changes."""
import json
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ccx import agents, allowlist  # noqa: E402
from ccx.config import DEFAULT_TIERS  # noqa: E402
from test_allowlist_enforce_1059 import QUIET, Base  # noqa: E402
from test_ccx import FAKES  # noqa: E402

OUT = "a-model-the-list-does-not-have"      # a model outside every list below
KEYS = {"DEEPSEEK_API_KEY": "sk-test", "CCX_DSH_BIN": str(FAKES / "fake_dsh.py")}


class Hand(Base):
    """One run per case; the list limits `agent` to the model its first rung uses."""

    def setUp(self):
        super().setUp()
        self.env.update(KEYS)

    def settings(self, permissions=None, providers=None):
        """Write the user's overrides (<hub>/ccx/tiers.toml): {(cli, mode): [args]} and {provider: [args]}."""
        lines = []
        for (cli, mode), args in (permissions or {}).items():
            lines += [f"[permissions.{cli}]", f"{mode} = {json.dumps(args)}"]
        for name, args in (providers or {}).items():
            lines += [f"[providers.{name}]", f"args = {json.dumps(args)}"]
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def first_model(self, agent):
        out = self.j("run", "--from", "user", "--to", agent, "--tier", "T2", "--mode", "read", *QUIET, "--dry-run", "x")
        return out["first_rung"].split(":")[1]

    def starts(self, name):
        """The fake CLI processes of this agent that began a run (a version probe is not one)."""
        return [c for c in self.calls() if c.get("agent") == name
                and (c.get("argv") or [""])[0] not in ("--version", "-V")]

    def run_to(self, agent, *extra):
        return self.ccx("run", "--from", "user", "--to", agent, "--tier", "T2", "--mode", "read", *QUIET, *extra, "x")

    def refused(self, agent, where, *, listed):
        r = self.run_to(agent)
        out = json.loads(r.stdout)
        self.assertFalse(out["ok"], r.stdout + r.stderr)
        self.assertEqual(self.starts(agent), [], "a model outside the list was started")
        err = out.get("summary")             # a refusal at the start of an attempt is told in the summary
        self.assertTrue(err, r.stdout)
        for needle in (where, "security.allowed_models", "not started", OUT, *listed):
            self.assertIn(needle, err)
        rec = self.rec(out["run_id"])
        self.assertEqual(rec["model_allowlist"]["action"], "stop")
        self.assertEqual(rec["model_allowlist"]["wanted"], OUT)
        self.assertEqual(rec["model_allowlist"]["agent"], agent)
        return err

    def started_ok(self, agent, *extra):
        out = self.j("run", "--from", "user", "--to", agent, "--tier", "T2", "--mode", "read", *QUIET, *extra, "x",
                     env=KEYS)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.starts(agent)), 1)
        return out


# ---- the four adapters: a model outside the list in [permissions] --------------------------------------------------

class TestPermissionsPerAgent(Hand):
    def check(self, agent, args):
        model = self.first_model(agent)
        self.allow(f"{agent}:{model}")
        self.settings(permissions={(agent, "read"): args})
        self.refused(agent, f"[permissions].{agent}.read", listed=[model])

    def test_claude(self):
        self.check("claude", ["--model", OUT])

    def test_codex(self):
        self.check("codex", ["-c", 'sandbox_mode="read-only"', "--model", OUT])

    def test_gemini(self):
        self.check("gemini", ["--approval-mode", "plan", "-m", OUT])

    def test_dsh(self):
        self.check("dsh", ["--model", OUT])


# ---- the spellings --------------------------------------------------------------------------------------------------

class TestSpellings(Hand):
    def test_claude_equals_form(self):
        model = self.first_model("claude")
        self.allow(f"claude:{model}")
        self.settings(permissions={("claude", "read"): [f"--model={OUT}"]})
        self.refused("claude", "[permissions].claude.read", listed=[model])

    def test_claude_fallback_model(self):
        model = self.first_model("claude")
        self.allow(f"claude:{model}")
        self.settings(permissions={("claude", "read"): ["--fallback-model", OUT]})
        self.refused("claude", "[permissions].claude.read", listed=[model])

    def test_claude_fallback_list_with_one_model_outside(self):
        model = self.first_model("claude")
        self.allow(f"claude:{model}")
        self.settings(permissions={("claude", "read"): ["--fallback-model", f"{model},{OUT}"]})
        self.refused("claude", "[permissions].claude.read", listed=[model])

    def test_codex_short_form(self):
        model = self.first_model("codex")
        self.allow(f"codex:{model}")
        self.settings(permissions={("codex", "read"): ["-m", OUT]})
        self.refused("codex", "[permissions].codex.read", listed=[model])

    def test_codex_config_override(self):
        model = self.first_model("codex")
        self.allow(f"codex:{model}")
        self.settings(permissions={("codex", "read"): ["-c", f'model="{OUT}"']})
        self.refused("codex", "[permissions].codex.read", listed=[model])

    def test_codex_long_config_override(self):
        model = self.first_model("codex")
        self.allow(f"codex:{model}")
        self.settings(permissions={("codex", "read"): [f"--config=model={OUT}"]})
        self.refused("codex", "[permissions].codex.read", listed=[model])

    def test_gemini_equals_form(self):
        model = self.first_model("gemini")
        self.allow(f"gemini:{model}")
        self.settings(permissions={("gemini", "read"): [f"--model={OUT}"]})
        self.refused("gemini", "[permissions].gemini.read", listed=[model])

    def test_finder_reads_every_spelling_and_only_model_keys(self):
        claude, codex, gemini = (agents.get(n).model_args for n in ("claude", "codex", "gemini"))
        self.assertEqual(claude(["--model", "a", "--fallback-model", "b,c", "--model=d", "--fallback-model=e"]),
                         ["a", "b", "c", "d", "e"])
        self.assertEqual(claude(["--effort", "high", "--allowed-tools", "Read Grep"]), [])
        self.assertEqual(codex(["-m", "a", "-mb", "--model", "c", "--model=d", "-c", 'model="e"', "-cmodel=f",
                                "--config", "model=g", "--config=model=h"]), list("abcdefgh"))
        self.assertEqual(codex(["-c", 'model_provider="deepseek"', "-c", "model_reasoning_effort=high", "-c",
                                'agents.default_subagent_model="x"', "-c", 'model_providers.deepseek.name="D"']), [])
        self.assertEqual(gemini(["-m", "a", "--model=b", "--approval-mode", "plan"]), ["a", "b"])
        self.assertEqual(claude(["--model"]), [""])             # a flag with no value is still a model argument

    def test_the_shipped_settings_carry_no_model_argument(self):
        with open(DEFAULT_TIERS, "rb") as f:
            cfg = tomllib.load(f)
        for cli, modes in cfg["permissions"].items():
            for mode, args in modes.items():
                self.assertEqual(agents.get(cli).model_args(args), [], f"[permissions].{cli}.{mode}")
        for name, pv in cfg["providers"].items():
            cli = pv.get("agent", "claude")
            self.assertEqual(agents.get(cli).model_args([str(a) for a in pv.get("args") or []]), [],
                             f"[providers].{name}.args")


# ---- [providers].<name>.args ---------------------------------------------------------------------------------------

class TestProviderArgs(Hand):
    def test_provider_args_with_a_model_outside_the_list(self):
        self.allow("deepseek:deepseek-flash")
        self.settings(providers={"deepseek": ["--model", OUT]})
        r = self.ccx("run", "--from", "codex", "--provider", "deepseek", "--model", "deepseek-flash", "--mode", "read",
                     *QUIET, "x")
        out = json.loads(r.stdout)
        self.assertFalse(out["ok"], r.stdout + r.stderr)
        self.assertEqual(self.starts("claude"), [])
        for needle in ("[providers].deepseek.args", "security.allowed_models", "not started", OUT, "deepseek-flash"):
            self.assertIn(needle, out["summary"])
        self.assertNotIn("[permissions]", out["summary"])

    def test_provider_args_of_a_codex_provider(self):
        self.allow("deepseek-codex:deepseek-flash")
        shipped = ["-c", 'model_provider="deepseek"']
        self.settings(providers={"deepseek-codex": [*shipped, "-c", f'model="{OUT}"']})
        r = self.ccx("run", "--from", "claude", "--provider", "deepseek-codex", "--model", "deepseek-flash",
                     "--mode", "read", *QUIET, "x")
        out = json.loads(r.stdout)
        self.assertFalse(out["ok"], r.stdout + r.stderr)
        self.assertEqual(self.starts("codex"), [])
        self.assertIn("[providers].deepseek-codex.args", out["summary"])

    def test_provider_args_with_a_listed_model_start_as_before(self):
        self.allow("deepseek:deepseek-flash")
        self.settings(providers={"deepseek": ["--model", "deepseek-flash"]})
        out = self.j("run", "--from", "codex", "--provider", "deepseek", "--model", "deepseek-flash", "--mode", "read",
                     *QUIET, "x")
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.starts("claude")), 1)


# ---- what is not stopped --------------------------------------------------------------------------------------------

class TestStillStarts(Hand):
    def test_a_listed_model_in_the_arguments_starts(self):
        model = self.first_model("codex")
        self.allow(f"codex:{model}")
        self.settings(permissions={("codex", "read"): ["-c", 'sandbox_mode="read-only"', "-m", model]})
        self.started_ok("codex")

    def test_a_second_listed_model_in_the_arguments_starts(self):
        model = self.first_model("claude")
        self.allow(f"claude:{model}", f"claude:{OUT}")
        self.settings(permissions={("claude", "read"): ["--fallback-model", OUT]})
        self.started_ok("claude")

    def test_an_agent_the_list_does_not_limit_starts(self):
        self.allow("codex:gpt-6-luna")                           # only codex is limited
        self.settings(permissions={("claude", "read"): ["--model", OUT]})
        self.started_ok("claude")

    def test_no_list_starts_and_the_record_has_no_allowlist_item(self):   # "not read" is the unit test below
        self.settings(permissions={("claude", "read"): ["--model", OUT]})
        self.started_ok("claude")
        rec = self.rec(self.j("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "read", *QUIET,
                              "x", env=KEYS)["run_id"])
        self.assertNotIn("model_allowlist", rec)

    def test_the_reader_is_not_called_without_a_list_or_for_an_unlimited_agent(self):
        def boom(args):
            raise AssertionError("an argument list was read")
        sources = [("[permissions].claude.read", ["--model", OUT])]
        self.assertEqual(allowlist.handwritten({}, "claude", sources, boom), {"allowed": True})
        cfg = {"security": {"allowed_models": ["codex:gpt-6-luna"]}}
        self.assertEqual(allowlist.handwritten(cfg, "claude", sources, boom), {"allowed": True})
        self.assertEqual(allowlist.handwritten(cfg, "codex", sources, None), {"allowed": True})   # no spellings known
        v = allowlist.handwritten(cfg, "codex", sources, lambda a: list(a[1:]))
        self.assertFalse(v["allowed"])
        self.assertEqual((v["where"], v["wanted"], v["agent"]), ("[permissions].claude.read", OUT, "codex"))


if __name__ == "__main__":
    unittest.main()
