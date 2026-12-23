"""#917 PR B: `ccx way --preset NAME --dry-run`: reading [presets], who does each stage and why it cannot start.
Nothing runs: which agent CLIs exist is replaced per test, and no test starts one."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import agents, pipeline, runners  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402
from test_ways import WayEnv  # noqa: E402

ALL = ("codex", "claude", "gemini")


@pytest.fixture
def repo(tmp_path):
    d = tmp_path / "work"
    d.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)
    return d


@pytest.fixture
def have(monkeypatch):
    """Which agent CLIs this "machine" has; codex, claude and gemini unless a test says otherwise."""
    def set_(*names):
        monkeypatch.setattr(runners, "find_bin", lambda a: f"/fake/{a}" if a in names else None)
    set_(*ALL)
    return set_


def conf(text: str) -> None:
    p = paths()
    p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
    p.user_tiers.write_text(text, encoding="utf-8")


def stages(*rows: str) -> None:
    conf("[presets.t]\nstages = [" + ", ".join(rows) + "]\n")


def lineup(cwd: Path, name: str = "t", caller: str = "claude") -> pipeline.Lineup:
    p = paths()
    return pipeline.resolve(p, load_config(p), name, cwd=cwd, caller=caller)


def who(x: pipeline.Lineup) -> list:
    return [(s.kind, s.rung) for s in x.seats]


# ------------------------------------------------------------------ reading [presets]

@pytest.mark.parametrize("row, words", [
    ('{ kind = "build" }, { kind = "docs", path = ["*.md"] }', "stage 2 (docs): unknown field 'path'"),
    ('{ kind = "build" }, { kind = "docs", paths = [] }', "stage 2 (docs), field paths: a non-empty list"),
    ('{ kind = "build" }, { kind = "docs", paths = "*.md" }', "field paths: a non-empty list"),
    ('{ kind = "build" }, { kind = "docs", paths = [""] }', "field paths: a non-empty list"),
    ('{ kind = "build", paths = ["*.md"] }', "stage 1 (build), field paths: only a docs stage"),
    ('{ kind = "test" }, { kind = "build" }', "stage 1, field kind: 'test' is not supported yet"),
    ('{ use = "codex:gpt-6.1-sol:low" }', "stage 1, field kind: None is not supported yet"),
    ('{ kind = "build", use = [] }', "field use: a text agent:model:effort, or a non-empty list"),
    ('{ kind = "build", use = 3 }', "field use: a text"),
    ('{ kind = "build", use = "codex" }', "field use: role assignment must be agent:model:effort"),
    ('{ kind = "build", use = "nobody:x:low" }', "field use: unknown role agent 'nobody'"),
    ('{ kind = "build", use = ["codex:x:low", "codex:x:huge"] }', "field use: unknown role effort 'huge'"),
    ('{ kind = "build", note = 3 }', "field note: must be a text"),
    ('{ kind = "plan" }', "no build stage"),
    ('{ kind = "build" }, { kind = "build" }', "more than one build stage"),
    ('{ kind = "review" }, { kind = "build" }', "the only order is plan, build, review, docs"),
    ('"build"', "stage 1: must be a table"),
])
def test_a_wrong_preset_names_the_stage_and_field(repo, have, row, words):
    stages(row)
    with pytest.raises(ValueError) as e:
        lineup(repo)
    assert words in str(e.value), str(e.value)


@pytest.mark.parametrize("text, words", [
    ('[presets.t]\nstage = []\n', "unknown field 'stage'"),
    ('[presets.t]\nstages = []\n', "field stages: a non-empty list"),
    ('[presets]\nt = "build"\n', "must be a table"),
    ('presets = 3\n', "[presets] must be a table"),
])
def test_a_wrong_preset_table(repo, have, text, words):
    conf(text)
    with pytest.raises(ValueError, match=None) as e:
        lineup(repo)
    assert words in str(e.value), str(e.value)


def test_unknown_name_lists_the_configured_ones_and_another_bad_preset_is_not_read(repo, have):
    conf('[presets.broken]\nstages = [{ kind = "nope" }]\n')
    with pytest.raises(ValueError, match="configured: broken, code, full"):
        lineup(repo, "nothing")
    assert lineup(repo, "code").ok


# ------------------------------------------------------------------ who does each stage

def test_built_in_presets_name_no_vendor_and_follow_the_lead(repo, have):
    x = lineup(repo, "full")
    assert x.ok, x.problems
    assert who(x) == [("plan", "claude:opus:high"), ("build", "codex:gpt-6.1-sol:medium"),
                      ("review", "claude:sonnet:medium"), ("docs", "claude:haiku:low")]
    assert [s.mode for s in x.seats] == ["read", "write", "read", "write"]
    assert who(lineup(repo, "code", "codex")) == [("plan", "codex:gpt-6.1-sol:high"), ("build", "claude:sonnet:medium"),
                                                  ("review", "codex:gpt-6.1-sol:medium")]
    built_in = load_config(paths())["presets"]
    assert all(set(s) == {"kind"} for name in ("code", "full") for s in built_in[name]["stages"])


def test_your_preset_of_the_same_name_replaces_the_built_in_one(repo, have):
    conf('[presets.code]\nstages = [{ kind = "build", use = "claude:haiku:low", note = "small" }]\n')
    x = lineup(repo, "code")
    assert who(x) == [("build", "claude:haiku:low")] and x.seats[0].note == "small" and x.seats[0].source == "preset"


def test_auto_model_and_effort_take_the_stage_tier(repo, have):
    stages('{ kind = "plan", use = "codex:auto:auto" }', '{ kind = "build", use = "claude:opus:auto" }',
           '{ kind = "docs", use = "gemini:auto:default", paths = ["*.md", "docs/**"] }')
    x = lineup(repo)
    assert who(x) == [("plan", "codex:gpt-6.1-sol:high"), ("build", "claude:opus:medium"),
                      ("docs", "gemini:flash-lite:default")]
    assert x.seats[2].paths == ("*.md", "docs/**")
    assert "Gemini is experimental: never run on a real machine" in x.notes


def test_a_review_stage_that_names_no_effort_takes_no_guessed_low_one(repo, have):
    use = '"codex:gpt-6.3-astra:%s"'
    stages('{ kind = "build", use = %s }' % (use % "auto"), '{ kind = "review", use = %s }' % (use % "auto"))
    assert [s.effort for s in lineup(repo).seats] == ["medium", "xhigh"]
    stages('{ kind = "build", use = %s }' % (use % "auto"), '{ kind = "review", use = %s }' % (use % "low"))
    assert lineup(repo).seats[1].effort == "low"


def test_a_model_of_another_vendor_stops_it_and_the_model_is_not_dropped(repo, have):
    stages('{ kind = "build", use = "claude:gpt-6.1-sol:low" }')
    x = lineup(repo)
    assert not x.ok and x.seats[0].rung == ""
    assert "gpt-6.1-sol is a codex model" in x.problems[0]


def test_other_means_another_vendor_than_this_pipelines_build(repo, have):
    stages('{ kind = "plan", use = "other:auto:auto" }', '{ kind = "build", use = "claude:sonnet:medium" }',
           '{ kind = "review", use = "other:auto:auto" }')
    x = lineup(repo)                    # build is claude (the lead's), so plan and review go to codex
    assert who(x) == [("plan", "codex:gpt-6.1-sol:high"), ("build", "claude:sonnet:medium"),
                      ("review", "codex:gpt-6.1-sol:medium")]
    stages('{ kind = "build", use = "other:auto:auto" }')
    assert who(lineup(repo, caller="codex")) == [("build", "claude:sonnet:medium")]


def test_other_with_one_vendor_only_refuses_instead_of_taking_the_same_one(repo, have):
    have("claude")
    stages('{ kind = "build", use = "claude:sonnet:medium" }', '{ kind = "review", use = "other:auto:auto" }')
    x = lineup(repo)
    assert not x.ok and x.seats[1].rung == ""
    assert "stage 2 (review)" in x.problems[0] and "codex is not installed" in x.problems[0]
    assert "claude" not in x.seats[1].problem.replace("(claude)", "")


def test_other_with_a_model_no_other_vendor_has_refuses(repo, have):
    stages('{ kind = "build", use = "codex:gpt-6.1-sol:low" }', '{ kind = "review", use = "other:gpt-6-luna:low" }')
    x = lineup(repo)
    assert not x.ok and "gpt-6-luna is a codex model" in x.problems[0]


def test_an_unsettled_build_leaves_other_unsettled(repo, have):
    stages('{ kind = "build", use = "dsh:auto:auto" }', '{ kind = "review", use = "other:auto:auto" }')
    x = lineup(repo)
    assert len(x.problems) == 2 and "the build stage, which was not settled" in x.problems[1]


def test_a_missing_vendor_refuses_the_whole_pipeline(repo, have):
    have("claude")
    stages('{ kind = "plan", use = "claude:opus:high" }', '{ kind = "build", use = "codex:gpt-6.1-sol:medium" }')
    x = lineup(repo)
    assert not x.ok and x.problems == ("stage 2 (build): codex is not installed",)


def test_a_list_takes_the_first_that_could_start_before_anything_runs(repo, have):
    have("claude", "codex")
    stages('{ kind = "build", use = "codex:gpt-6.1-sol:low" }',
           '{ kind = "docs", use = ["gemini:pro", "claude:haiku:low"] }')
    x = lineup(repo)
    assert x.ok, x.problems
    assert x.seats[1].rung == "claude:haiku:low" and x.seats[1].skipped == ("gemini is not installed",)
    assert "docs: gemini is not installed; using claude:haiku:low" in x.notes
    assert "Gemini is experimental: never run on a real machine" in x.notes      # wherever it is named
    have("claude", "codex", "gemini")
    assert lineup(repo).seats[1].rung == "gemini:pro:default"


def test_the_default_build_takes_another_vendor_that_is_there(repo, have):
    have("claude", "gemini")
    x = lineup(repo, "code")
    assert x.ok, x.problems                    # agents.others puts the installed vendor first
    assert x.seats[1].rung == "gemini:flash:default" and "Gemini is experimental: never run on a real machine" in x.notes
    have("claude")
    assert not lineup(repo, "code").ok


@pytest.mark.parametrize("only", ["codex", "claude"])
def test_with_one_vendor_the_default_build_says_what_it_wanted_and_how_to_go_on(repo, have, only):
    have(only)
    x = lineup(repo, "code", only)
    build = x.seats[1]
    assert not x.ok and build.rung == ""
    assert build.source == f"default: another vendor than the lead ({only})"
    assert "is not installed" in build.problem
    assert build.problem.endswith("Fix: set `use` on this stage in a preset of your own, or "
                                  "`ccx roles set build <agent>:<model>:<effort>`")
    assert [s.problem for s in (x.seats[0], x.seats[2])] == ["", ""]


def test_who_leads_is_needed_only_when_a_stage_falls_back(repo, have):
    x = lineup(repo, "code", "user")
    assert not x.ok and all("add --from" in s.problem or "not settled" in s.problem for s in x.seats)
    stages('{ kind = "build", use = "codex:gpt-6.1-sol:low" }')
    assert lineup(repo, caller="user").ok


def test_not_a_git_repository(tmp_path, have):
    d = tmp_path / "plain"
    d.mkdir()
    for cwd in (d, tmp_path / "gone"):
        x = lineup(cwd, "code")
        assert not x.ok and "is not a git repository" in x.problems[0]


def test_a_reported_logged_out_agent_refuses_unless_readiness_is_off(repo, have):
    stages('{ kind = "build", use = "codex:gpt-6.1-sol:low" }')
    agents.cache_login(paths(), "codex", False)
    assert lineup(repo).problems == ("stage 1 (build): codex is not logged in",)
    conf('[routing]\nrequire_ready = false\n[presets.t]\nstages = [{ kind = "build", use = "codex:auto:low" }]\n')
    x = lineup(repo)
    assert x.ok and any("not logged in" in n for n in x.notes)


def test_provider_variable_and_daily_budget(repo, have, monkeypatch):
    stages('{ kind = "build", use = "deepseek:deepseek-flash:high" }')
    assert "DEEPSEEK_API_KEY" in lineup(repo).problems[0]
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-not-a-key")
    assert lineup(repo).ok, lineup(repo).problems
    conf('[providers.deepseek]\ndaily_usd = 0.0\n[presets.t]\nstages = [{ kind = "build", use = "deepseek:auto:auto" }]\n')
    assert "budget is used up" in lineup(repo).problems[0]


def test_a_provider_lead_takes_its_own_first_model(repo, have, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-not-a-key")
    x = lineup(repo, "code", "deepseek")
    assert x.ok, x.problems
    assert x.seats[0].rung == "deepseek:deepseek-flash:high"          # claude's T3 effort, the CLI it runs on


# ------------------------------------------------------------------ [roles]

def test_roles_of_the_stage_name_are_used_when_the_stage_has_no_use(repo, have):
    conf('[roles]\nplan = "codex:gpt-6.1-sol:low"\nbuild = "gemini:auto:auto"\n'
         'review = "auto:auto:high"\n[roles.defaults.plan]\nmode = "write"\ncheck = "pytest"\n'
         '[presets.t]\nstages = [{ kind = "plan" }, { kind = "build", use = "claude:sonnet:low" }, '
         '{ kind = "review" }]\n')
    x = lineup(repo)
    assert who(x) == [("plan", "codex:gpt-6.1-sol:low"), ("build", "claude:sonnet:low"),
                      ("review", "claude:sonnet:high")]
    assert x.seats[0].source.startswith("role plan (") and x.seats[1].source == "preset"
    assert x.seats[0].mode == "read"                       # the role's mode is not adopted
    assert "plan: role plan also sets check, mode; a preset does not use them" in x.notes
    assert not any(n.startswith("build:") for n in x.notes)


def test_project_roles_win_and_a_template_is_not_used(repo, have):
    conf('[roles]\nbuild = "claude:sonnet:low"\n')
    (repo / ".ccx" / "briefs" / "templates").mkdir(parents=True)
    (repo / ".ccx" / "roles.toml").write_text('[roles]\nbuild = "codex:gpt-6-luna:low"\n', encoding="utf-8")
    (repo / ".ccx" / "briefs" / "templates" / "build.md").write_text("{task}", encoding="utf-8")
    x = lineup(repo, "code")
    assert x.seats[1].rung == "codex:gpt-6-luna:low" and "roles.toml" in x.seats[1].source
    assert "build: role build also sets a brief template; a preset does not use them" in x.notes


def test_a_role_that_cannot_be_used_does_not_fall_back(repo, have):
    have("claude")
    conf('[roles]\nbuild = "codex:gpt-6.1-sol:low"\n')
    assert lineup(repo, "code").seats[1].problem == "codex is not installed"


def test_an_unrelated_bad_role_is_in_the_way_only_when_roles_are_read(repo, have):
    bad = '[roles]\nelsewhere = "nobody:x:low"\n'
    conf(bad)
    with pytest.raises(ValueError) as e:
        lineup(repo, "code")
    assert "unknown role agent 'nobody'" in str(e.value) and "give every stage a `use`" in str(e.value)
    conf(bad + '[presets.t]\nstages = [{ kind = "build", use = "codex:gpt-6.1-sol:low" }]\n')
    assert lineup(repo).ok


# ------------------------------------------------------------------ security.allowed_models

def test_a_model_the_list_leaves_out_is_said_in_the_preview_and_nothing_starts(repo, have):
    conf('[security]\nallowed_models = ["codex:gpt-6-luna"]\n')
    x = lineup(repo, "code")
    assert not x.ok and len(x.problems) == 1
    assert "codex:gpt-6.1-sol is not in security.allowed_models (codex allows: gpt-6-luna)" in x.problems[0]
    conf('[security]\nallowed_models = ["codex:gpt-6-luna"]\n'
         '[presets.t]\nstages = [{ kind = "build", use = "codex:gpt-6-luna:low" }]\n')
    assert lineup(repo).ok, lineup(repo).problems          # the listed model can start, with the list still on


def test_the_list_is_not_a_reason_to_go_on_to_the_next_choice(repo, have):
    conf('[security]\nallowed_models = ["codex:gpt-6-luna"]\n[presets.t]\n'
         'stages = [{ kind = "build", use = ["codex:gpt-6.1-sol:low", "claude:haiku:low"] }]\n')
    x = lineup(repo)
    assert not x.ok and x.seats[0].agent == "codex" and "allowed_models" in x.problems[0]


def test_a_handwritten_model_argument_and_an_unreadable_list(repo, have):
    base = '[presets.t]\nstages = [{ kind = "build", use = "codex:gpt-6-luna:low" }]\n[security]\n'
    conf(base + 'allowed_models = ["codex:gpt-6-luna"]\n'
         '[permissions.codex]\nwrite = ["-m", "gpt-6-astra"]\n')
    x = lineup(repo)
    assert not x.ok and "[permissions].codex.write passes a model argument" in x.problems[0]
    conf(base + 'allowed_models = ["codex"]\n')
    with pytest.raises(ValueError, match="allowed_models"):
        lineup(repo)


# ------------------------------------------------------------------ past cost

def test_past_cost_needs_five_runs_of_the_same_model_and_kind(repo, have):
    p = paths()
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"run_id": f"r{i}", "mode": "write", "rungs": ["codex:gpt-6.1-sol:high"], "ae_usd": i / 10}
            for i in range(1, 6)]
    rows += [{"run_id": "e", "mode": "write", "rungs": ["codex:gpt-6.1-sol:low"], "ae_usd": 9, "label": "eval-x"},
             {"run_id": "o", "mode": "read", "rungs": ["claude:opus:high"], "ae_usd": 1},
             {"run_id": "s", "mode": "write", "rungs": ["codex:gpt-6.1-sol:low"], "ae_usd": "1"},
             {"type": "verify", "run_id": "r1", "ok": True}]
    p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    costs = pipeline.past_costs(p, lineup(repo, "code").seats)
    assert costs["build"] == "median $0.3000 of 5 write runs"
    assert costs["plan"] == "unknown (fewer than 5 recorded read runs)"


# ------------------------------------------------------------------ the command

class TestCommand(WayEnv):
    def way(self, *args, code=0, env=None):
        r = self.ccx("way", "--from", "claude", "--cwd", str(self.work), *args, env={**self.env, **(env or {})})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def nothing_ran(self):
        self.assertEqual(self.calls(), [])               # no fake CLI was started (they do not log --version)
        self.assertFalse((self.hub / "ccx" / "runs").exists())
        self.assertFalse((self.hub / "ccx" / "ledger.jsonl").exists())

    def test_dry_run_prints_the_lineup_the_sources_and_the_cost_warning(self):
        out = self.way("--preset", "full", "--check", "python -V", "--dry-run", "change x")
        self.assertTrue(out["can_start"], out)
        self.assertTrue(out["experimental"])
        self.assertEqual([s["stage"] for s in out["stages"]], ["plan", "build", "review", "docs"])
        self.assertEqual(out["stages"][1]["from"], "default: another vendor than the lead (claude)")
        self.assertIn("38.7x", out["cost_warning"])
        self.assertIn("unknown", out["stages"][0]["past_cost"])
        self.assertFalse(any("--check" in n for n in out["notes"]))
        out = self.way("--preset", "code", "--dry-run", "--yes", "--kind", "code", "--label", "x", "change x")
        self.assertTrue(any("UNVERIFIED" in n for n in out["notes"]))
        self.nothing_ran()

    def test_dry_run_that_cannot_start_exits_1(self):
        conf_ = self.hub / "ccx" / "tiers.toml"
        conf_.parent.mkdir(parents=True, exist_ok=True)
        conf_.write_text('[security]\nallowed_models = ["codex:other"]\n', encoding="utf-8")
        out = self.way("--preset", "code", "--dry-run", "change x", code=1)
        self.assertFalse(out["can_start"])
        self.assertIn("allowed_models", out["problems"][0])
        self.nothing_ran()

    def test_without_yes_nothing_runs(self):
        # #917 PR C: with --yes it runs (tests/test_pipeline_run_917.py); without it, the lineup and $0
        out = self.way("--preset", "code", "change x", code=1)
        self.assertEqual(out["ran"], False)
        self.assertIn("nothing ran, $0", out["next"])
        self.assertIn("unknown preset", self.way("--preset", "nope", "change x", code=3)["error"])
        self.nothing_ran()

    def test_routing_mode_off_refuses_as_before(self):
        conf_ = self.hub / "ccx" / "tiers.toml"
        conf_.parent.mkdir(parents=True, exist_ok=True)
        conf_.write_text('[routing]\nmode = "off"\n', encoding="utf-8")
        out = self.way("--preset", "code", "change x")
        self.assertEqual(out["routing_mode"], "off")
        self.assertTrue(self.way("--preset", "code", "--dry-run", "change x")["can_start"])
        self.nothing_ran()

    def test_routing_mode_off_with_force_does_not_announce_a_delegation(self):
        conf_ = self.hub / "ccx" / "tiers.toml"
        conf_.parent.mkdir(parents=True, exist_ok=True)
        conf_.write_text('[routing]\nmode = "off"\n', encoding="utf-8")
        r = self.ccx("way", "--from", "claude", "--cwd", str(self.work), "--preset", "code", "--force", "change x")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(json.loads(r.stdout)["ran"])
        self.assertNotIn("delegates this one anyway", r.stderr)
        self.nothing_ran()

    def test_options_that_pick_who_or_read_records_are_refused(self):
        for args, word in ((("--risk", "low"), "--risk"), (("--risk=critical",), "--risk"),
                           (("--risk=low",), "--risk"), (("--ri", "low"), "--risk"),
                           (("--with", "codex"), "--with"), (("--stats",), "--stats")):
            out = self.way("--preset", "code", *args, "--dry-run", "change x", code=3)
            self.assertIn(word, out["error"])
            self.assertIn("--preset", out["error"])
        self.assertIn("give the task", self.way("--preset", "code", "--dry-run", code=3)["error"])
        self.nothing_ran()

    def test_help_marks_it_experimental(self):
        text = " ".join(self.ccx("way", "-h").stdout.split())
        self.assertIn("--preset NAME experimental, effect Unknown", text)
        self.assertIn("with --preset the whole pipeline", text)
        self.assertIn("default low", text)
