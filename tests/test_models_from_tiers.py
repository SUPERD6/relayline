"""#919 B4: the model names ccx's own code needs come from [tiers] (fake CLIs only).

TestShippedTable pins what each place did with the names written into the code, with the table as shipped.
TestChangedTable changes the table and expects the same place to follow it.
"""
import json
import sys
import time
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import context, leadcost, plan, report, tiermodels  # noqa: E402
from ccx.commands.common import resolve  # noqa: E402
from ccx.config import DEFAULT_TIERS, Paths, load_config  # noqa: E402
from ccx.delegate import Request  # noqa: E402
from test_ccx import Env  # noqa: E402

USAGE = {"input_tokens": 5, "cache_write_tokens": 0, "cached_input_tokens": 200_000, "output_tokens": 300}


class Table(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)

    def table(self, text: str) -> None:
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text(text, encoding="utf-8")

    # ---- the lead's model ladder
    def docs_session(self, model="claude-opus-5-5") -> Path:
        usage = {"input_tokens": 5, "cache_read_input_tokens": 200_000, "output_tokens": 300}
        rows = [{"type": "assistant", "message": {"id": f"m{i}", "model": model, "usage": usage, "content": [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": "docs/README.md"}}]}} for i in range(10)]
        f = self.work / "lead.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return f

    def suggest(self, model="claude-opus-5-5") -> dict:
        return leadcost.suggest(self.p, "claude", self.docs_session(model))

    def report_saving(self) -> float:
        data = report.collect(self.p, include_lead=False)
        data["events"].append({"ts": time.time(), "agent": "claude", "role": "lead", "session": "s",
                               "model": "claude-opus-5-5", "usage": dict(USAGE), "ae": 10.0})
        return report.summarize(self.p, data)["totals"]["lead_one_rung_down_saving"]

    def saving_to(self, model: str) -> float:
        return round(10.0 - context.request_usd(self.p, "claude", model, USAGE), 2)

    # ---- the sub-agent model ccx sets for Codex when its quota is tight
    def tight_codex_run(self, *how: str) -> list[str]:
        f = self.home_codex / "sessions" / "2026" / "11" / "01" / "rollout-quota.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"primary": {
                                     "used_percent": 100, "window_minutes": 300,
                                     "resets_at": int(time.time()) + 3600}, "credits": {"has_credits": False}}}}) + "\n",
                     encoding="utf-8")                      # no credits: it stops there, so it may still be asked
        return self.codex_run(*how)

    def codex_run(self, *how: str) -> list[str]:
        r = self.ccx("run", "--from", "user", "--to", "codex", *(how or ("--tier", "T2")), "--review", "off", "x")
        sent = [c["argv"] for c in self.calls() if c["agent"] == "codex" and "exec" in c["argv"]]
        self.assertTrue(sent, r.stdout + r.stderr)
        return [a for a in sent[-1] if a.startswith("agents.default_subagent_model=")]

    # ---- the quota probe
    def probe_models(self) -> dict:
        r = self.ccx("quota", "--refresh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = {}
        for c in self.calls():
            flag = "--model" if c["agent"] == "claude" else "-m"
            if flag in c["argv"]:
                out[c["agent"]] = c["argv"][c["argv"].index(flag) + 1]
        return out

    # ---- strict_escalate's "is this the cheapest first rung?"
    def strict_first(self, model: str, effort: str = "low") -> str:
        cfg = load_config(self.p)
        cfg.setdefault("routing", {})["strict_escalate"] = True
        out = [{"rung": f"codex:{m}:{e}", "agent": "codex", "model": m, "effort": e}
               for m, e in ((model, effort), ("gpt-6-astra", "xhigh"))]
        req = Request(to="codex", model=model, effort=effort, tier="auto", mode="write", cwd=self.work, brief="x")
        return plan._strict_start(req, self.p, cfg, out)[0]["model"]

    # ---- whose model is `--model X` without --to
    def agent_for(self, model: str, caller: str = "claude") -> str:
        kw, _ = resolve({"to": "auto", "model": model, "brief": "x", "cwd": str(self.work)},
                        caller, self.p, load_config(self.p))
        return kw["to"]

    # ---- the same question for a model a role fixes
    def role_pick(self, role: str, caller: str) -> tuple[str, str]:
        """(the vendor asked of routing, the model used) for --role. Routing itself is replaced: it runs the
        vendor asked for (the caller's other one for auto) on a model called "routed"."""
        asked = []

        def routed(spec, who, p, cfg):
            asked.append(spec["to"])
            to = spec["to"] if spec["to"] != "auto" else ("codex" if who != "codex" else "claude")
            return {"to": to, "model": "routed", "effort": "medium", "tier": "auto"}, {}

        kw, _ = plan.resolve_role({"role": role, "to": "auto", "brief": "x", "cwd": str(self.work),
                                   "explicit": set()}, caller, self.p, load_config(self.p), resolve=routed)
        return asked[-1], kw["model"]


class TestShippedTable(Table):
    def test_ladder(self):
        self.assertEqual(leadcost.LADDER, {"claude": ["opus", "sonnet", "haiku"],
                                           "codex": ["gpt-6-astra", "gpt-6.1-sol", "gpt-6-luna"]})

    def test_ladder_in_the_shipped_file(self):
        with open(DEFAULT_TIERS, "rb") as f:               # the file itself: no fallback can fill in for it
            tiers = tomllib.load(f)["tiers"]
        for agent, ladder in (("claude", ["opus", "sonnet", "haiku"]),
                              ("codex", ["gpt-6-astra", "gpt-6.1-sol", "gpt-6-luna"])):
            self.assertEqual(list(dict.fromkeys(tiers[t][agent]["model"] for t in ("T4", "T3", "T2", "T1"))),
                             ladder, agent)

    def test_lead_suggestion(self):
        s = self.suggest()
        self.assertEqual([r["model"] for r in s["models"]], ["opus", "sonnet", "haiku"])
        self.assertEqual(s["suggestion"], "sonnet")

    def test_report_one_rung_down(self):
        self.assertEqual(self.report_saving(), self.saving_to("sonnet"))

    def test_tight_codex_sub_agents(self):
        self.assertEqual(self.tight_codex_run(), ['agents.default_subagent_model="gpt-6-luna"'])

    def listed(self, *models: str) -> None:
        self.table(f"[security]\nallowed_models = {json.dumps(list(models))}\n")

    def test_codex_sub_agents_with_a_list_and_quota_left(self):
        self.assertEqual(self.codex_run(), [])                      # no list: left to Codex
        self.listed("codex:gpt-6.1-sol", "codex:gpt-6-luna")
        self.assertEqual(self.codex_run(), ['agents.default_subagent_model="gpt-6.1-sol"'])
        self.assertEqual(self.codex_run("--tier", "T2", "--no-subagents"), [])
        self.listed("claude:sonnet")                                # a list that does not name codex
        self.assertEqual(self.codex_run(), [])

    def test_tight_codex_sub_agents_keep_to_the_list(self):
        named = ("--model", "gpt-6.1-sol", "--no-fallback")
        for how in ((), named):
            self.listed("codex:gpt-6.1-sol")
            self.assertEqual(self.tight_codex_run(*how), ['agents.default_subagent_model="gpt-6.1-sol"'], how)
            self.listed("codex:gpt-6.1-sol", "codex:gpt-6-luna")
            self.assertEqual(self.tight_codex_run(*how), ['agents.default_subagent_model="gpt-6-luna"'], how)
        self.listed("claude:sonnet")                                # a list that does not name codex: as without one
        self.assertEqual(self.tight_codex_run("--tier", "T1"), [])
        self.assertEqual(self.tight_codex_run(), ['agents.default_subagent_model="gpt-6-luna"'])

    def test_quota_probe(self):
        self.assertEqual(self.probe_models(), {"claude": "haiku", "codex": "gpt-6-luna"})

    def test_strict_start(self):
        self.assertEqual(self.strict_first("gpt-6-luna"), "gpt-6-astra")        # raised
        self.assertEqual(self.strict_first("gpt-6.1-sol", "medium"), "gpt-6.1-sol")

    def test_agent_of_a_model(self):
        for model, agent in (("gpt-6-luna", "codex"), ("o4-mini", "codex"), ("sonnet", "claude"),
                             ("claude-opus-5-5", "claude"), ("flash", "gemini"), ("pro", "gemini")):
            self.assertEqual(self.agent_for(model), agent, model)
        for model in ("fable", "deepseek-flash"):          # not recognised: the vendor the caller is not
            self.assertEqual(self.agent_for(model, "claude"), "codex", model)
            self.assertEqual(self.agent_for(model, "codex"), "claude", model)


class TestChangedTable(Table):
    def test_lead_suggestion(self):
        self.table('[tiers.T2]\nclaude = { model = "haiku" }\n')
        s = self.suggest()
        self.assertEqual([r["model"] for r in s["models"]], ["opus", "haiku"])
        self.assertEqual(s["suggestion"], "haiku")

    def test_report_one_rung_down(self):
        self.table('[tiers.T2]\nclaude = { model = "haiku" }\n')
        self.assertEqual(self.report_saving(), self.saving_to("haiku"))

    def test_tight_codex_sub_agents(self):
        self.table('[tiers.T1]\ncodex = { model = "my-small-model" }\n')
        self.assertEqual(self.tight_codex_run(), ['agents.default_subagent_model="my-small-model"'])

    def test_quota_probe(self):
        self.table('[tiers.T1]\nclaude = { model = "sonnet" }\ncodex = { model = "gpt-6.1-sol" }\n')
        self.assertEqual(self.probe_models(), {"claude": "sonnet", "codex": "gpt-6.1-sol"})

    def test_strict_start(self):
        self.table('[tiers.T1]\ncodex = { model = "my-small-model" }\n')
        self.assertEqual(self.strict_first("my-small-model"), "gpt-6-astra")
        self.assertEqual(self.strict_first("gpt-6-luna"), "gpt-6-astra")        # priors' lowest rung: still skipped

    def test_agent_of_a_model(self):
        self.table('[tiers.T4]\nclaude = { model = "fable" }\n')
        self.assertEqual(self.agent_for("fable", "claude"), "claude")

    def test_a_model_a_role_fixes(self):
        self.table('[roles]\nbuild = "auto:fable:medium"\n[tiers.T4]\nclaude = { model = "fable" }\n')
        self.assertEqual(self.role_pick("build", "claude"), ("claude", "fable"))

    def test_a_reviewer_role_with_one_vendor_drops_the_other_vendors_model(self):
        self.table('[roles]\nreview = "other:fable:medium"\n[tiers.T4]\nclaude = { model = "fable" }\n')
        with mock.patch.object(plan, "quota_candidates", return_value={"eligible": []}):
            self.assertEqual(self.role_pick("review", "codex"), ("codex", "routed"))


class TestUnusableTable(Table):
    """A row that can't be used falls back to the shipped name; nothing fails."""

    def test_wrong_types(self):
        for text in ('tiers = 5\n', '[tiers]\nT1 = "x"\n',
                     '[tiers.T1]\nclaude = "haiku"\ncodex = { model = 5, effort = [] }\n',
                     '[tiers.T1]\nclaude = { model = "" }\ncodex = { model = " " }\n'):
            self.table(text)
            cfg = load_config(self.p)
            self.assertEqual(tiermodels.ladder(cfg), leadcost.LADDER, text)
            self.assertEqual(tiermodels.model(cfg, "T1", "codex"), "gpt-6-luna", text)
            self.assertIsNone(tiermodels.agent_of(cfg, "fable"), text)

    def test_missing_rows(self):
        self.assertEqual(tiermodels.ladder({}), leadcost.LADDER)
        self.assertEqual(tiermodels.model({"tiers": {"T1": {}}}, "T1", "claude"), "haiku")

    def test_a_file_that_does_not_parse(self):
        self.table('[tiers.T1\n')
        self.assertEqual(tiermodels.load(self.p), {})
        self.assertEqual(self.suggest()["suggestion"], "sonnet")


class TestNamesFromAChangedTable(Table):
    def test_a_model_without_a_price_gets_no_made_up_saving(self):
        self.table('[tiers.T2]\nclaude = { model = "my-model" }\n')
        s = self.suggest()
        self.assertIsNone(s["suggestion"])
        self.assertIn("no price for 'my-model'", s["note"])
        self.assertNotIn("saving_per_100_turns", s)
        self.assertEqual({r["model"]: r["usd_per_turn"] is None for r in s["models"]},
                         {"opus": False, "my-model": True, "haiku": False})

    def test_two_neighbours_without_a_price(self):
        self.table('[tiers.T4]\nclaude = { model = "my-a" }\n[tiers.T3]\nclaude = { model = "my-a" }\n'
                   '[tiers.T2]\nclaude = { model = "my-b" }\n')
        s = self.suggest("my-a")
        self.assertIsNone(s["suggestion"])
        self.assertIn("no price for 'my-a' or 'my-b'", s["note"])
        self.assertNotIn("why", s)

    def test_the_longest_name_wins(self):
        ladders = {"codex": ["m-5", "m-5-mini"]}
        self.assertEqual(leadcost._rung_of("codex", "m-5-mini", ladders), "m-5-mini")
        self.assertEqual(leadcost._rung_of("codex", "m-5", ladders), "m-5")

    def test_a_name_in_two_columns_is_left_to_the_guess(self):
        self.table('[tiers.T4]\nclaude = { model = "shared" }\ncodex = { model = "shared" }\n')
        self.assertIsNone(tiermodels.agent_of(load_config(self.p), "shared"))


if __name__ == "__main__":
    unittest.main()
