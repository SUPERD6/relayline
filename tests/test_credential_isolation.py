"""#907: a provider run's child process gets only that provider's login, never the caller's other vendors' ones.
Fake CLIs and fake values only. `fake_vars` records the NAMES of the variables whose value starts with "fake-", so
a variable of the machine running the tests is never in it. Some older fields of the fakes (api_key, deepseek_key,
base_url) do record a value; every one the tests set is made up."""
import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import runners  # noqa: E402,F401  (imported first: ccx.agents alone hits an import cycle)
from ccx.config import Paths, load_config  # noqa: E402
from ccx.delegate import HOST_AUTH, _child_env  # noqa: E402
from test_ccx import Env  # noqa: E402

# the groups of the #909 plan, spelled out here on purpose: the test must not take its answer from the code
CLAUDE_LOGIN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AWS_API_KEY",
                "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_OAUTH_SCOPES",
                "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH", "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH")
SHARED = ("AWS_BEARER_TOKEN_BEDROCK",)
CLAUDE_ROUTE = ("ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
                "ANTHROPIC_AWS_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_FOUNDRY_BASE_URL",
                "ANTHROPIC_GOOGLE_CLOUD_BASE_URL", "ANTHROPIC_FOUNDRY_RESOURCE", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_MANTLE",
                "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD")
OPENAI = ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL")
GEMINI = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
PROVIDER_KEYS = ("DEEPSEEK_API_KEY", "MOONSHOT_API_KEY", "ZAI_API_KEY", "DASHSCOPE_API_KEY", "OPENROUTER_API_KEY")
INBOX = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN")
LISTED = CLAUDE_LOGIN + SHARED + CLAUDE_ROUTE + OPENAI + GEMINI + PROVIDER_KEYS
# not on the list: stays inherited (a fixed list, no suffix guessing); the last one is qwen's address, not a key
UNLISTED = ("GH_TOKEN", "AWS_ACCESS_KEY_ID", "MYTOOL_API_KEY", "DASHSCOPE_ANTHROPIC_BASE_URL")
CALLER = {name: "fake-" + name for name in LISTED + INBOX + UNLISTED}

# provider -> (model, what the child gets from the provider's own env table: name -> value)
PROVIDERS = {
    "deepseek": ("deepseek-flash", {"ANTHROPIC_API_KEY": "fake-DEEPSEEK_API_KEY"}),
    "kimi": ("kimi-k3.1-pro", {"ANTHROPIC_API_KEY": "fake-MOONSHOT_API_KEY"}),
    "glm": ("glm-5.3-flash", {"ANTHROPIC_API_KEY": "fake-ZAI_API_KEY"}),
    "qwen": ("qwen3.7-plus", {"ANTHROPIC_API_KEY": "fake-DASHSCOPE_API_KEY",
                              "ANTHROPIC_BASE_URL": "fake-DASHSCOPE_ANTHROPIC_BASE_URL"}),
    "openrouter": ("vendor/some-model", {"ANTHROPIC_API_KEY": "fake-OPENROUTER_API_KEY"}),
    "deepseek-codex": ("deepseek-flash", {"DEEPSEEK_API_KEY": "fake-DEEPSEEK_API_KEY"}),
}


def fake_names(env: dict) -> set:
    return {k for k, v in env.items() if v.startswith("fake-")}


def old_subscription_drop(name: str) -> bool:
    """quota.subscription_env as it was before #907."""
    return (name in {*HOST_AUTH, "CLAUDECODE", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_USE_BEDROCK",
                     "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"}
            or name.endswith(("_API_KEY", "_AUTH_TOKEN", "_BASE_URL")))


@pytest.fixture
def box():
    e = Env()
    e.setUp()
    user = Paths(e.hub).user_tiers
    user.parent.mkdir(parents=True, exist_ok=True)
    # kimi and openrouter ship without a price, and a daily cap can't be kept without one
    price = "{ input = 1.0, cached = 1.0, output = 1.0 }"
    user.write_text(f'[providers.kimi]\nprices."kimi-k3.1-pro" = {price}\n'
                    f'[providers.openrouter]\nprices."vendor/some-model" = {price}\n', encoding="utf-8")
    yield e
    e.tearDown()


def add_user_config(box, text: str) -> None:
    user = Paths(box.hub).user_tiers
    user.write_text(user.read_text(encoding="utf-8") + text, encoding="utf-8")


def provider_run(box, name, *extra_args, env=None, code=0):
    model = PROVIDERS[name][0]
    r = box.ccx("run", "--from", "user", "--provider", name, "--model", model, "--mode", "read", *extra_args, "x",
                env={**CALLER, **(env or {})})
    assert r.returncode == code, r.stdout + r.stderr
    return json.loads(r.stdout)


def record(box, run_id):
    return json.loads((box.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", PROVIDERS)
def test_provider_child_gets_only_its_own_login(box, name):
    provider_run(box, name)
    call = box.calls()[-1]
    own = PROVIDERS[name][1]
    assert set(call["fake_vars"]) == set(own) | set(UNLISTED)
    key = call["deepseek_key"] if call["agent"] == "codex" else call["api_key"]
    assert key == own["DEEPSEEK_API_KEY" if call["agent"] == "codex" else "ANTHROPIC_API_KEY"]


@pytest.mark.parametrize("name", PROVIDERS)
def test_switch_off_restores_the_old_inheritance(box, name):
    add_user_config(box, "[security]\nenv_scrub = false\n")
    out = provider_run(box, name)
    own = PROVIDERS[name][1]
    # as before #907: only HOST_AUTH is removed (and the lead's inbox), then the provider's own env table
    assert set(box.calls()[-1]["fake_vars"]) == set(own) | (set(CALLER) - set(HOST_AUTH) - set(INBOX))
    attempts = record(box, out["run_id"])["attempts"]
    assert [a.get("env_scrub") for a in attempts] == ["off"]
    assert "env_withheld" not in attempts[0]


@pytest.mark.parametrize("name", ["deepseek", "deepseek-codex"])
def test_record_names_what_was_withheld_and_no_value(box, name):
    out = provider_run(box, name)
    rec = record(box, out["run_id"])
    withheld = rec["attempts"][0]["env_withheld"]
    # not the ones the provider's own env table gives back (deepseek-through-Claude has its own address too)
    given = set(PROVIDERS[name][1]) | ({"ANTHROPIC_BASE_URL"} if name == "deepseek" else set())
    assert set(withheld) == set(LISTED) - given
    assert withheld == sorted(withheld)
    assert not [n for n in CALLER if "fake-" + n in json.dumps(rec)]
    assert "env_scrub" not in rec["attempts"][0]


# a Claude or OpenAI login or address of the caller's: never suggested for a provider's env table (#845)
NEVER_SUGGESTED = set(CLAUDE_LOGIN + SHARED + CLAUDE_ROUTE + OPENAI)


def named_in(hint: str) -> set:
    """The variables the withheld-variables sentence lists."""
    listed = hint.split("did not pass these variables to ", 1)[1].split(": ", 1)[1]
    return set(listed.split(";")[0].split(", "))


def test_hint_suggests_only_gemini_and_provider_keys_and_only_when_not_done(box):
    ok = provider_run(box, "deepseek")
    assert "did not pass" not in (ok.get("hint") or "")
    bad = provider_run(box, "deepseek", "--no-escalate", "--no-fallback", env={"FAKE_STATUS": "blocked"})
    assert (bad["status"], bad["ok"]) == ("blocked", False)
    hint = bad["hint"]
    assert "[providers.deepseek.env]" in hint
    assert named_in(hint) == set(GEMINI + PROVIDER_KEYS)
    assert "CLAUDE_CODE_OAUTH_REFRESH_TOKEN" not in hint            # the caller has it; adding it would send it away
    assert not named_in(hint) & NEVER_SUGGESTED
    assert "fake-" not in hint


def test_hint_says_nothing_about_logins_alone():
    from ccx import childenv
    for agent in ("deepseek", "claude"):                 # a provider run, and Claude under a provider lead
        record = {"attempts": [{"agent": agent, "env_withheld": sorted(NEVER_SUGGESTED)}]}
        assert childenv.hint(record) == ""


def test_hint_looks_at_the_provider_attempt_a_fallback_followed(box):
    bad = provider_run(box, "deepseek", "--effort", "max", env={"FAKE_STATUS": "blocked"})   # top of its ladder
    attempts = record(box, bad["run_id"])["attempts"]
    assert attempts[-1]["agent"] == "claude" and "env_withheld" not in attempts[-1]
    assert "ZAI_API_KEY" in bad["hint"] and "[providers.deepseek.env]" in bad["hint"]


@pytest.mark.parametrize("kind", ["quota", "capacity", "timeout", "env", "user_stopped", "error"])
def test_hint_stays_out_of_failures_a_variable_did_not_cause(kind):
    from ccx import childenv
    attempts = [{"agent": "deepseek", "env_withheld": ["ZAI_API_KEY"]}]
    assert "ZAI_API_KEY" in childenv.hint({"kind": "check_failed", "attempts": attempts})
    assert childenv.hint({"kind": kind, "attempts": attempts}) == ""


def test_hint_after_a_quota_stop_is_not_added(box):
    r = box.ccx("run", "--from", "user", "--provider", "deepseek", "--model", "deepseek-flash", "--mode", "read",
                "--no-fallback", "x", env={**CALLER, "FAKE_STATUS": "quota"})
    out = json.loads(r.stdout)
    assert out["kind"] == "quota"
    assert "did not pass" not in out["hint"]


def test_hint_for_claude_under_a_provider_lead(box):
    argv = ("run", "--from", "deepseek", "--to", "claude", "--tier", "T1", "--mode", "read", "--no-escalate",
            "--no-fallback", "x")
    lead = {**CALLER, "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic", "FAKE_STATUS": "blocked"}
    # logins, addresses, and keys it did not get before #907 either: nothing to say
    out = json.loads(box.ccx(*argv, env=lead).stdout)
    assert out["status"] == "blocked" and "did not pass" not in (out.get("hint") or "")
    # a key a custom provider names, which it did get before #907
    add_user_config(box, '[providers.mine]\nenv = { ANTHROPIC_API_KEY = "$MYCORP_SECRET" }\n')
    hint = json.loads(box.ccx(*argv, env={**lead, "MYCORP_SECRET": "fake-MYCORP_SECRET"}).stdout)["hint"]
    assert named_in(hint) == {"MYCORP_SECRET"} and "security.env_pass" in hint and "#909" in hint
    # no switch that would also drop the provider runs' protection, and no provider env table: this is not one
    assert "env_scrub" not in hint and "[providers." not in hint


@pytest.mark.parametrize("arg", ['model_providers="x"', "model_providers=1", 'model_providers.mine="x"'])
def test_an_odd_model_providers_argument_names_nothing(arg):
    from ccx import childenv
    assert childenv.args_key_names({"args": ["-c", arg]}) == set()


def test_the_machines_own_logins_are_out_of_the_tests():
    assert set(LISTED) & set(os.environ) == set()          # tests/conftest.py takes them out


def test_interrupted_attempt_keeps_the_withheld_names(tmp_path):
    from ccx import recover
    p = Paths(Path(os.environ["CCX_HUB"]))
    run_dir = p.runs / "20261205-000000-907907"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({
        "run_id": run_dir.name, "state": "running", "to": "deepseek", "ts": time.time(), "attempts": [],
        "current": {"n": 0, "agent": "deepseek", "cli": "claude", "model": "deepseek-flash", "t0": time.time(),
                    "env_withheld": ["ZAI_API_KEY"]}}), encoding="utf-8")
    rec = recover.close_dead(p, run_dir.name, "killed", "interrupted", "test", "test")
    assert rec["attempts"][0]["env_withheld"] == ["ZAI_API_KEY"]


def test_claude_started_by_a_provider_lead_gets_no_login(box):
    with mock.patch.dict(os.environ, {**CALLER, "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"}):
        report = {}
        env = _child_env("claude", "r907", report=report)
    assert fake_names(env) == {"GH_TOKEN", "AWS_ACCESS_KEY_ID"}       # the suffix rule stays on this branch
    assert "ANTHROPIC_CUSTOM_HEADERS" in report["env_withheld"]


def custom_config():
    cfg = load_config()
    cfg["providers"]["mine"] = {"agent": "codex", "env": {"MINE_FLAG": "1"}, "args": [
        "-c", 'model_provider="mine"', "-c", 'model_providers.mine.env_key="MYCORP_SECRET"',
        "-c", 'model_providers.mine.env_http_headers={ "X-Org" = "MYCORP_ORG" }',
        "--config=model_providers.mine2.env_key=MYCORP_OTHER", "-c", 'model_providers.mine3.env_key="OPENAI_API_KEY"']}
    cfg["providers"]["other"] = {"env": {"ANTHROPIC_API_KEY": "$OTHER_CORP_SECRET",
                                         "ANTHROPIC_BASE_URL": "$OTHER_CORP_ADDRESS"}}
    return cfg


CORP = ("MYCORP_SECRET", "MYCORP_ORG", "MYCORP_OTHER", "OTHER_CORP_SECRET", "OTHER_CORP_ADDRESS")


@pytest.mark.parametrize("agent, kept", [
    ("mine", {"MYCORP_SECRET", "MYCORP_ORG", "MYCORP_OTHER", "OTHER_CORP_ADDRESS"}),
    ("other", {"OTHER_CORP_ADDRESS"}),
])
def test_keys_named_by_custom_providers(agent, kept):
    cfg = custom_config()
    with mock.patch.dict(os.environ, {n: "fake-" + n for n in CORP + ("OPENAI_API_KEY",)}):
        env = _child_env("codex", "r907", {"MINE_FLAG": "1"}, provider=True, cfg=cfg, agent=agent)
    # OPENAI_API_KEY was already withheld before #907: naming it in args does not bring it back
    assert fake_names(env) & {*CORP, "OPENAI_API_KEY"} == kept


def test_host_auth_stays_frozen_and_inside_the_new_groups():
    from ccx import childenv
    assert childenv.HOST_AUTH == HOST_AUTH == (
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_SCOPES", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH", "CLAUDE_CODE_MESSAGING_TOKEN",
        "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH", "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")
    assert set(HOST_AUTH) <= childenv.login_names(load_config()) | set(childenv.INBOX)
    assert childenv.login_names(load_config()) == set(LISTED)       # the shipped config adds no other name
    assert set(childenv.INBOX) == set(INBOX)


def test_subscription_env_only_ever_drops_more():
    from ccx.quota import subscription_env
    caller = {**CALLER, "CLAUDECODE": "1", "CLAUDE_CODE_SIMPLE": "1", "MINE_AUTH_TOKEN": "fake-x"}
    old = {k for k in caller if not old_subscription_drop(k)}
    assert set(subscription_env(caller, scrub=False)) == old
    new = set(subscription_env(caller))
    assert new <= old
    assert new == {"GH_TOKEN", "AWS_ACCESS_KEY_ID"}
    provider = _child_env_names(caller)
    assert new <= provider                              # whatever a provider run drops, this drops too


def _child_env_names(caller):
    with mock.patch.dict(os.environ, caller):
        env = _child_env("claude", "r907", {"PLACEHOLDER": "1"}, provider=True, agent="deepseek")
    return {k for k in env if k in caller}


@pytest.mark.parametrize("scrub", [True, False])
def test_quota_probes_never_see_the_leads_inbox(box, scrub):
    if not scrub:
        add_user_config(box, "[security]\nenv_scrub = false\n")
    r = box.ccx("quota", "--refresh", env=CALLER)
    assert r.returncode == 0, r.stdout + r.stderr
    probes = [c for c in box.calls() if "-p" in c["argv"] or "exec" in c["argv"]]
    assert sorted(c["agent"] for c in probes) == ["claude", "codex"]
    for call in probes:
        got = set(call["fake_vars"])
        assert not got & set(INBOX)
        expected = {"GH_TOKEN", "AWS_ACCESS_KEY_ID"} if scrub else {
            n for n in CALLER if n not in INBOX and not old_subscription_drop(n)}
        assert got == expected


def test_switch_must_be_true_or_false(box):
    add_user_config(box, '[security]\nenv_scrub = "no"\n')
    r = box.ccx("run", "--from", "user", "--provider", "deepseek", "--model", "deepseek-flash", "x", env=CALLER)
    assert r.returncode != 0 and "security.env_scrub must be true or false" in r.stdout + r.stderr
    assert not box.calls()


def test_switch_can_be_set_from_the_command_line(box):
    assert box.ccx("config", "set", "security.env_scrub", "false").returncode == 0
    assert load_config(Paths(box.hub))["security"]["env_scrub"] is False
