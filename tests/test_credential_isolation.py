"""#907 / #909: a sub-agent's process gets its own login, never the caller's other vendors' ones.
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
INBOX = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
         "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")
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
    """childenv.subscription_env as it was before #907."""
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
    assert attempts[-1]["agent"] == "claude" and attempts[-1]["env_rule"] == "native"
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
    assert named_in(hint) == {"MYCORP_SECRET"} and 'ccx config set security.env_pass "MYCORP_SECRET"' in hint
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
    from ccx.childenv import subscription_env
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


# ---- #909: native sub-agents

# the #909 plan's table, by name of the CLI: what of the list a native sub-agent keeps
NATIVE_KEEPS = {
    "claude": CLAUDE_LOGIN + SHARED + CLAUDE_ROUTE + ("OPENAI_BASE_URL",),
    "codex": CLAUDE_ROUTE + OPENAI,
    "dsh": CLAUDE_ROUTE + ("OPENAI_BASE_URL", "DEEPSEEK_API_KEY"),
    "gemini": CLAUDE_ROUTE + ("OPENAI_BASE_URL",) + GEMINI,
}
FAKES = Path(__file__).resolve().parent / "fakes"
OTHER_CLIS = {"CCX_DSH_BIN": str(FAKES / "fake_dsh.py"), "CCX_GEMINI_BIN": str(FAKES / "fake_gemini.py")}


def native_run(box, to, *extra_args, env=None):
    r = box.ccx("run", "--from", "user", "--to", to, "--tier", "T2", "--mode", "read", "--no-escalate",
                "--no-fallback", *extra_args, "x", env={**CALLER, **OTHER_CLIS, **(env or {})})
    return r, json.loads(r.stdout)


def got_by_child(box) -> set:
    return set(box.calls()[-1]["fake_vars"])


@pytest.mark.parametrize("to", NATIVE_KEEPS)
def test_native_child_keeps_its_own_login_and_loses_the_others(box, to):
    r, out = native_run(box, to)
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.calls()[-1]["agent"] == to
    assert got_by_child(box) == set(NATIVE_KEEPS[to]) | set(UNLISTED)
    rec = record(box, out["run_id"])
    attempt = rec["attempts"][0]
    assert attempt["env_rule"] == "native"
    assert set(attempt["env_withheld"]) == set(LISTED) - set(NATIVE_KEEPS[to])
    assert not [n for n in CALLER if "fake-" + n in json.dumps(rec)]


@pytest.mark.parametrize("to", NATIVE_KEEPS)
def test_switch_off_leaves_native_children_as_before(box, to):
    add_user_config(box, '[security]\nenv_scrub = false\nenv_pass = ["ZAI_API_KEY"]\n')
    r, out = native_run(box, to)
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == set(CALLER) - set(INBOX)
    attempt = record(box, out["run_id"])["attempts"][0]
    assert attempt["env_scrub"] == "off" and "env_withheld" not in attempt


def test_fallback_from_a_provider_drops_that_providers_key(box):
    provider_run(box, "deepseek", "--effort", "max", env={"FAKE_STATUS": "blocked"})
    assert box.calls()[-1]["agent"] == "claude"
    assert got_by_child(box) == set(NATIVE_KEEPS["claude"]) | set(UNLISTED)


def test_a_key_a_custom_provider_names_stays_out_of_native_children(box):
    add_user_config(box, '[providers.mine]\nenv = { ANTHROPIC_API_KEY = "$MYCORP_SECRET" }\n')
    r, _ = native_run(box, "claude", env={"MYCORP_SECRET": "fake-MYCORP_SECRET"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "MYCORP_SECRET" not in got_by_child(box)


def test_an_adapter_the_table_does_not_know_gets_no_login():
    from ccx import childenv
    env, _ = childenv.for_native(dict(CALLER), load_config(), "someday")
    assert set(env) == set(UNLISTED)


# ---- security.env_pass

def test_env_pass_gives_names_back_to_a_native_child(box):
    add_user_config(box, '[security]\nenv_pass = ["gemini_api_key", "ZAI_API_KEY", "OPENAI_API_KEY", '
                         '"CLAUDE_CODE_MESSAGING_TOKEN"]\n')
    r, out = native_run(box, "claude")
    assert r.returncode == 0, r.stdout + r.stderr
    given = {"GEMINI_API_KEY", "ZAI_API_KEY", "OPENAI_API_KEY"}
    assert got_by_child(box) == set(NATIVE_KEEPS["claude"]) | set(UNLISTED) | given     # never the lead's inbox
    assert not given & set(record(box, out["run_id"])["attempts"][0]["env_withheld"])


EVERY_LISTED = "[security]\nenv_pass = " + json.dumps(list(LISTED + INBOX)) + "\n"


def test_env_pass_cannot_send_a_claude_or_openai_login_to_a_provider(box):
    add_user_config(box, EVERY_LISTED)
    provider_run(box, "deepseek")
    call = box.calls()[-1]
    assert got_by_child(box) == {"ANTHROPIC_API_KEY"} | set(GEMINI + PROVIDER_KEYS) | set(UNLISTED)
    assert call["api_key"] == "fake-DEEPSEEK_API_KEY"              # the provider's own, not the caller's


@pytest.mark.parametrize("scrub", [True, False])
def test_env_pass_for_claude_under_a_provider_lead(box, scrub):
    add_user_config(box, EVERY_LISTED + ("" if scrub else "env_scrub = false\n"))
    with mock.patch.dict(os.environ, {**CALLER, "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"}):
        env = _child_env("claude", "r909", cfg=load_config(Paths(box.hub)))
    kept = fake_names(env)
    if scrub:
        assert kept == set(GEMINI + PROVIDER_KEYS) | {"GH_TOKEN", "AWS_ACCESS_KEY_ID"}
    else:
        assert kept == {n for n in CALLER if n not in INBOX and not old_subscription_drop(n)}


def test_env_pass_is_replaced_not_added_to_and_set_from_the_command_line(box):
    add_user_config(box, '[security]\nenv_pass = ["ZAI_API_KEY"]\n')
    assert box.ccx("config", "set", "security.env_pass", "GEMINI_API_KEY; MOONSHOT_API_KEY").returncode == 0
    assert load_config(Paths(box.hub))["security"]["env_pass"] == ["GEMINI_API_KEY", "MOONSHOT_API_KEY"]
    r, _ = native_run(box, "claude")
    assert r.returncode == 0, r.stdout + r.stderr
    assert {"GEMINI_API_KEY", "MOONSHOT_API_KEY"} <= got_by_child(box)
    assert "ZAI_API_KEY" not in got_by_child(box)
    assert box.ccx("config", "set", "security.env_pass", "").returncode == 0
    assert load_config(Paths(box.hub))["security"]["env_pass"] == []


@pytest.mark.parametrize("raw", ["*_API_KEY", "A=1", "1ABC", "A,B"])
def test_env_pass_rejects_what_is_not_a_variable_name(box, raw):
    r = box.ccx("config", "set", "security.env_pass", raw)
    assert r.returncode != 0 and "variable name" in r.stdout + r.stderr


@pytest.mark.parametrize("value", ['"ZAI_API_KEY"', '["*_API_KEY"]', "[1]"])
def test_a_bad_env_pass_stops_the_run_before_anything_starts(box, value):
    add_user_config(box, f"[security]\nenv_pass = {value}\n")
    r = box.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "x", env=CALLER)
    assert r.returncode != 0 and "security.env_pass" in r.stdout + r.stderr
    assert not box.calls()


# ---- the names a person's own Codex setup points at

NAMED = ('[model_providers.one]\nenv_key = "ZAI_API_KEY"\n'
         '[model_providers.two]\nenv_http_headers = { "X-Org" = "GEMINI_API_KEY" }\n')
CODEX_BASE = set(NATIVE_KEEPS["codex"]) | set(UNLISTED)


def codex_config(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.toml").write_text(text, encoding="utf-8")
    return folder


def test_codex_env_key_of_the_users_config_passes(box):
    codex_config(box.home_codex, NAMED)
    r, _ = native_run(box, "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == CODEX_BASE | {"ZAI_API_KEY", "GEMINI_API_KEY"}


def test_codex_env_key_does_not_pass_to_another_cli(box):
    codex_config(box.home_codex, NAMED)
    r, _ = native_run(box, "claude")
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == set(NATIVE_KEEPS["claude"]) | set(UNLISTED)


def test_the_task_directorys_codex_config_widens_nothing(box):
    codex_config(box.work / ".codex", NAMED)
    r, _ = native_run(box, "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == CODEX_BASE


def test_a_lean_run_ignores_the_users_config_and_so_does_ccx(box):
    codex_config(box.home_codex, NAMED)
    r, _ = native_run(box, "codex", "--model", "gpt-6-luna", "--effort", "low")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "--ignore-user-config" in box.calls()[-1]["argv"]
    assert got_by_child(box) == CODEX_BASE


def test_a_broken_codex_config_passes_nothing_and_says_so(box):
    codex_config(box.home_codex, NAMED + 'secret_looking = "fake-in-the-file\n')
    r, out = native_run(box, "codex")
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == CODEX_BASE
    warning = [line for line in r.stderr.splitlines() if "env_key" in line]
    assert len(warning) == 1 and "TOMLDecodeError" in warning[0] and "config.toml" in warning[0]
    assert "fake-in-the-file" not in r.stderr
    attempt = record(box, out["run_id"])["attempts"][0]
    assert "TOMLDecodeError" in attempt["env_note"] and "fake-in-the-file" not in json.dumps(attempt)


def codex_env(monkeypatch, argv=(), report=None) -> set:
    """What a native Codex child gets of the listed names (direct call; the caller's environment is all fake)."""
    for name, value in CALLER.items():
        monkeypatch.setenv(name, value)
    return fake_names(_child_env("codex", "r909", argv=list(argv), report=report))


def test_a_relative_codex_home_is_not_read(monkeypatch, tmp_path):
    codex_config(tmp_path / "rel", NAMED)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CODEX_HOME", "rel")
    report = {}
    assert codex_env(monkeypatch, report=report) == CODEX_BASE
    assert "relative" in report["env_note"]


def test_without_codex_home_the_childs_user_folder_is_read(monkeypatch, tmp_path):
    codex_config(tmp_path / "me" / ".codex", NAMED)
    monkeypatch.delenv("CODEX_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    assert codex_env(monkeypatch) == CODEX_BASE | {"ZAI_API_KEY", "GEMINI_API_KEY"}


def test_codex_overrides_on_the_command_line_count_without_the_users_config(monkeypatch, tmp_path):
    codex_config(Path(os.environ["CODEX_HOME"]), NAMED)
    argv = ["exec", "--ignore-user-config", "-c", 'model_providers.m.env_key="MOONSHOT_API_KEY"']
    assert codex_env(monkeypatch, argv) == CODEX_BASE | {"MOONSHOT_API_KEY"}


@pytest.mark.parametrize("config, argv, kept", [
    ('model_provider = "amazon-bedrock"\n', [], True),
    ('model_provider = "amazon-bedrock-runtime"\n', [], True),
    ('profile = "b"\n[profiles.b]\nmodel_provider = "amazon-bedrock"\n', [], True),
    ("", ["-c", 'model_provider="amazon-bedrock"'], True),
    ("", ["--config=model_provider=amazon-bedrock"], True),
    ('model_provider = "amazon-bedrock"\n', ["-c", 'model_provider="openai"'], False),
    ('model_provider = "openai"\n[model_providers.amazon-bedrock]\nname = "x"\n', [], False),
    ('model_provider = "amazon-bedrock"\n', ["--ignore-user-config"], False),
])
def test_codex_on_bedrock_keeps_the_bedrock_token(monkeypatch, config, argv, kept):
    codex_config(Path(os.environ["CODEX_HOME"]), config)
    assert codex_env(monkeypatch, argv) == CODEX_BASE | ({"AWS_BEARER_TOKEN_BEDROCK"} if kept else set())


# ---- what the receipt of a run that did not finish says

@pytest.mark.parametrize("to", NATIVE_KEEPS)
def test_native_hint_gives_the_whole_new_env_pass_value(box, to):
    add_user_config(box, '[security]\nenv_pass = ["MYTOOL_API_KEY"]\n')
    _, out = native_run(box, to, env={"FAKE_STATUS": "blocked"})
    assert out["status"] == "blocked", out
    hint = out["hint"]
    named = set(GEMINI + PROVIDER_KEYS) - set(NATIVE_KEEPS[to])
    assert named_in(hint) == named and not named_in(hint) & NEVER_SUGGESTED
    assert 'ccx config set security.env_pass "MYTOOL_API_KEY;' + ";".join(sorted(named)) + '"' in hint
    assert "env_scrub" not in hint and "[providers." not in hint and "fake-" not in hint


def test_native_hint_never_repeats_a_login_already_passed(box):
    add_user_config(box, '[security]\nenv_pass = ["OPENAI_API_KEY"]\n')
    _, out = native_run(box, "claude", env={"FAKE_STATUS": "blocked"})
    hint = out["hint"]
    assert "security.env_pass" in hint and "OPENAI" not in hint and "ccx config set security.env_pass \"" not in hint


def test_a_finished_native_run_gets_no_hint(box):
    _, out = native_run(box, "claude")
    assert out["ok"] and "did not pass" not in (out.get("hint") or "")


# ---- review of PR 918: the receipt never depends on the settings being readable

def blocked_native_run(box) -> str:
    _, out = native_run(box, "claude", env={"FAKE_STATUS": "blocked"})
    assert "ccx config set security.env_pass" in out["hint"]
    return out["run_id"]


@pytest.mark.parametrize("breakage", ['broken = "\n', '[security]\nenv_pass = "ZAI_API_KEY"\n'])
def test_show_still_answers_with_broken_settings(box, breakage):
    run_id = blocked_native_run(box)
    add_user_config(box, breakage)
    r = box.ccx("show", run_id)
    assert r.returncode == 0, r.stdout + r.stderr
    hint = json.loads(r.stdout)["hint"]
    assert "ZAI_API_KEY" in named_in(hint)                       # still says what was withheld
    assert "ccx config set" not in hint and "Z;A;I" not in hint


def test_the_receipt_reads_the_settings_only_when_it_has_to(box):
    from ccx import receipt
    run_id = blocked_native_run(box)
    rec = record(box, run_id)
    cfg = load_config(Paths(box.hub))
    with mock.patch.object(receipt, "load_config", side_effect=AssertionError("read again")):
        assert "ccx config set" in receipt.compact(rec, cfg)["hint"]       # the caller's, not read again
        for attempt in rec["attempts"]:
            attempt.pop("env_withheld")                                      # nothing withheld: nothing to read
        assert "did not pass" not in (receipt.compact(rec).get("hint") or "")


# ---- review of PR 918: only a config override on the command line is one

@pytest.mark.parametrize("argv", [
    ["-c", "model_providers.m.env_key=ZAI_API_KEY"], ["--config", "model_providers.m.env_key=ZAI_API_KEY"],
    ["--config=model_providers.m.env_key=ZAI_API_KEY"], ["-cmodel_providers.m.env_key=ZAI_API_KEY"],
    ["-c=model_providers.m.env_key=ZAI_API_KEY"],
])
def test_every_spelling_of_an_override_counts(monkeypatch, argv):
    assert codex_env(monkeypatch, argv) == CODEX_BASE | {"ZAI_API_KEY"}


def test_an_item_that_is_not_an_override_names_nothing(monkeypatch):
    argv = ["exec", "-o", "model_providers.m.env_key=ZAI_API_KEY", "model_providers.m.env_key=GEMINI_API_KEY",
            "model_provider=amazon-bedrock"]
    assert codex_env(monkeypatch, argv) == CODEX_BASE


# ---- review of PR 918: a Bedrock choice in a profile file is not read; env_pass is the way

@pytest.mark.parametrize("passed", [False, True])
def test_bedrock_chosen_in_a_profile_file_needs_env_pass(monkeypatch, passed):
    home = codex_config(Path(os.environ["CODEX_HOME"]), "")
    (home / "b.config.toml").write_text('model_provider = "amazon-bedrock"\n', encoding="utf-8")
    cfg = load_config()
    if passed:
        cfg["security"]["env_pass"] = ["AWS_BEARER_TOKEN_BEDROCK"]
    for name, value in CALLER.items():
        monkeypatch.setenv(name, value)
    got = fake_names(_child_env("codex", "r909", argv=["exec", "--profile", "b"], cfg=cfg))
    assert got == CODEX_BASE | ({"AWS_BEARER_TOKEN_BEDROCK"} if passed else set())


# ---- #910: a provider with no env table is a provider all the same

PRICE = "prices.some-model = { input = 1.0, cached = 1.0, output = 1.0 }\n"          # no daily cap can be kept without
ONLY_ARGS = {
    "codex": (f'[providers.mine]\n{PRICE}agent = "codex"\nargs = ["-c", \'model_provider="mine"\', '
              '"-c", \'model_providers.mine.env_key="MYCORP_SECRET"\']\n'),
    "claude": f'[providers.mine]\n{PRICE}args = ["--settings", "mine.json"]\n',
}


def only_args_run(box, cli, **env):
    add_user_config(box, ONLY_ARGS[cli])
    r = box.ccx("run", "--from", "user", "--provider", "mine", "--model", "some-model", "--mode", "read",
                "--no-escalate", "--no-fallback", "x", env={**CALLER, "MYCORP_SECRET": "fake-MYCORP_SECRET", **env})
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.calls()[-1]["agent"] == cli
    return json.loads(r.stdout)


@pytest.mark.parametrize("cli", ONLY_ARGS)
def test_a_provider_with_no_env_table_gets_no_other_vendors_login(box, cli):
    out = only_args_run(box, cli)
    # MYCORP_SECRET stays in both: the Codex one names it in its own args, for the Claude one it is on no list
    assert got_by_child(box) == set(UNLISTED) | {"MYCORP_SECRET"}
    attempt = record(box, out["run_id"])["attempts"][0]
    assert attempt["env_rule"] == "provider" and "OPENAI_API_KEY" in attempt["env_withheld"]


@pytest.mark.parametrize("cli", ONLY_ARGS)
def test_a_provider_with_no_env_table_runs_as_any_provider_does(box, cli):
    """#954: what a run is told and what is booked goes by the provider's name, not by whether it has an env table."""
    windows = json.dumps({"seven_day": {"utilization": 0.5, "resetsAt": 1900000000}})
    out = only_args_run(box, cli, FAKE_QUOTA_CLAUDE=windows)
    argv = box.calls()[-1]["argv"]
    attempt = record(box, out["run_id"])["attempts"][0]
    if cli == "claude":
        assert "--bare" in argv                               # the person's own sign-in is not read
        assert not (box.hub / "ccx" / "quota.jsonl").exists()          # nor are its limits taken for theirs
    else:
        off = [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"]
        assert {"multi_agent", "multi_agent_v2", "apps", "plugins"} <= set(off)
    assert attempt["agent"] == "mine" and attempt["cost_usd"] is None        # Claude's own prices are not its


def test_the_same_limits_from_claude_itself_are_kept(box):
    """The other half of the test above: what the fake says is kept when Claude itself ran."""
    windows = json.dumps({"seven_day": {"utilization": 0.5, "resetsAt": 1900000000}})
    r = box.ccx("run", "--from", "user", "--to", "claude", "--mode", "read", "--no-escalate", "--no-fallback", "x",
                env={"FAKE_QUOTA_CLAUDE": windows})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "--bare" not in box.calls()[-1]["argv"] and (box.hub / "ccx" / "quota.jsonl").exists()
    assert record(box, json.loads(r.stdout)["run_id"])["attempts"][0]["cost_usd"] is not None


@pytest.mark.parametrize("table", ["[providers.mine]\nargs = []\n", '[providers.mine]\nagent = "codex"\n',
                                   '[providers.mine]\nargs = ["--verbose"]\nenv = {}\n',
                                   # Codex takes the server from its configuration, never from the environment
                                   '[providers.mine]\nagent = "codex"\nargs = ["-c", "model_reasoning_effort=high"]\n',
                                   '[providers.mine]\nagent = "codex"\nenv = { MY_KEY = "k", OPENAI_BASE_URL = "u" }\n',
                                   '[providers.mine]\nagent = "codex"\nargs = ["-c", "model_provider=openai"]\n'])
def test_a_provider_that_names_no_server_and_key_is_refused_before_it_starts(box, table):
    add_user_config(box, table)
    before = len(box.calls())
    r = box.ccx("run", "--from", "user", "--provider", "mine", "--model", "some-model", "--mode", "read", "x", env=CALLER)
    said = r.stdout + r.stderr
    assert r.returncode != 0 and "[providers.mine]" in said and "--to c" in said
    assert len(box.calls()) == before


@pytest.mark.parametrize("args", [["-c", 'model_provider="mine"'], ['-cmodel_provider="mine"'], ["-c=model_provider=mine"],
                                  ["--config", "model_provider = 'mine'"], ["--config=model_provider=mine"]])
def test_every_way_codex_takes_its_server_from_counts(args):
    from ccx.config import provider_env, provider_ready
    cfg = {"providers": {"mine": {"agent": "codex", "args": args}, "none": {"agent": "codex", "env": {"K": "v"}}}}
    assert provider_env(cfg, "mine") == ("codex", {}) and provider_ready(cfg, "mine")
    assert not provider_ready(cfg, "none") and provider_ready({"providers": {
        "own": {"agent": "codex", "env": {"CODEX_HOME": "/x"}}}}, "own")


OWN = ["-c", 'model_provider="own"', "-c", 'model_providers.own.base_url="https://me:pw@llm.example.com:8443/v1?k=secret"']
SIGN_IN = ["-c", "model_providers.own.requires_openai_auth=true"]


@pytest.mark.parametrize("args, config, sent_to", [
    ([*OWN, *SIGN_IN], "", "llm.example.com:8443"),
    (OWN, "[model_providers.own]\nrequires_openai_auth = true\n", "llm.example.com:8443"),
    (SIGN_IN[:1] + ['model_provider="own"', *SIGN_IN], "", "OpenAI"),                     # no address: OpenAI's own
    ([], "", "OpenAI"),                                                                  # only a CODEX_HOME of its own
    ([], 'openai_base_url = "https://proxy.example.com/v1"\n', "proxy.example.com"),
    (OWN, "", None),
    ([*OWN, *SIGN_IN, "-c", 'model_providers.own.env_key="OWN_KEY"'], "", None),          # its own key comes first
    ([*OWN, *SIGN_IN, "--ignore-user-config"], "not toml at all [", "llm.example.com:8443"),
    (OWN, "not toml at all [", None),
    ([], "not toml at all [", "the address in its settings"),
    ([*SIGN_IN, "-c", 'model_provider=["own"]'], "", None),                                        # Codex refuses it itself
    ([], 'model_provider = { a = 1 }\n[model_providers]\nown = 3\n', None),
    ([*SIGN_IN, *OWN[:2], "-c", 'model_providers.own.base_url="https://[::1]:8443/v1"'], "", "[::1]:8443"),
    *[([*SIGN_IN, *OWN[:2], "-c", f'model_providers.own.base_url="https://me:{pw}@llm.example.com/v1"'], "",
       "the address in its settings") for pw in ("pw#secret", "12/secret", "12?secret", "12#secret")],
    ([*SIGN_IN, *OWN[:2], "-c", "model_providers.own.base_url=3"], "", "the address in its settings"),
])
def test_a_provider_on_the_openai_sign_in_is_said_with_where_it_goes(tmp_path, args, config, sent_to, capsys):
    from ccx.childenv import codex_login_note
    (tmp_path / "config.toml").write_text(config, encoding="utf-8")
    line = codex_login_note("mine", {"CODEX_HOME": str(tmp_path)}, args)
    assert (line is None) if sent_to is None else (f"sign-in in {tmp_path} and sends it to {sent_to};" in line)
    rest = (line or "").replace(str(tmp_path), "")
    assert not any(x in rest for x in ("secret", "pw", "me:", "12"))
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("args", [["--profile", "work"], ["--profile=work"], ["-p", "work"], ["-pwork"]])
def test_the_line_goes_by_the_profile_too(tmp_path, args):
    from ccx.childenv import codex_login_note
    env, file = {"CODEX_HOME": str(tmp_path)}, tmp_path / "work.config.toml"
    (tmp_path / "config.toml").write_text('openai_base_url = "https://first.example.com"\n'
                                          "[model_providers.own]\nrequires_openai_auth = true\n", encoding="utf-8")
    file.write_text('openai_base_url = "https://proxy.example.com/v1"\n', encoding="utf-8")
    assert "sends it to proxy.example.com;" in codex_login_note("mine", env, args)
    own = 'model_provider = "own"\n[model_providers.own]\nbase_url = "https://own.example.com"\n'
    file.write_text(own, encoding="utf-8")
    assert "sends it to own.example.com;" in codex_login_note("mine", env, args)          # its table is in both files
    file.write_text(own + 'env_key = "OWN_KEY"\n', encoding="utf-8")
    assert codex_login_note("mine", env, args) is None


def test_the_line_names_the_variable_that_comes_before_the_sign_in(tmp_path):
    from ccx.childenv import codex_login_note
    line = codex_login_note("mine", {"CODEX_HOME": str(tmp_path), "CODEX_API_KEY": "fake-key"}, [*OWN, *SIGN_IN])
    assert "uses the OpenAI key in CODEX_API_KEY and sends it to llm.example.com:8443;" in line
    assert "fake-key" not in line and "sign-in" not in line


def test_the_sign_in_line_is_said_once_and_stays_in_the_record(box):
    add_user_config(box, f"[providers.mine]\n{PRICE}agent = \"codex\"\nargs = {json.dumps([*OWN, *SIGN_IN])}\n")
    r = box.ccx("run", "--from", "user", "--provider", "mine", "--model", "some-model", "--mode", "read", "--no-escalate",
                "--no-fallback", "x")
    assert r.returncode == 0, r.stdout + r.stderr
    said = record(box, json.loads(r.stdout)["run_id"])["provider_login"]
    assert "provider mine uses the OpenAI sign-in" in said and r.stderr.count(said) == 1


def test_a_missing_provider_key_names_the_relay_too(box):
    r = box.ccx("run", "--from", "user", "--provider", "deepseek", "--model", "deepseek-flash", "--mode", "read", "x")
    assert r.returncode != 0 and "DEEPSEEK_API_KEY" in r.stdout + r.stderr
    assert "security.env_pass" in r.stdout + r.stderr


@pytest.mark.parametrize("cli", ONLY_ARGS)
def test_switch_off_leaves_a_provider_with_no_env_table_as_before(box, cli):
    add_user_config(box, "[security]\nenv_scrub = false\n")
    only_args_run(box, cli)
    assert got_by_child(box) == set(CALLER) - set(INBOX) | {"MYCORP_SECRET"}


def test_env_pass_for_a_provider_with_no_env_table(box):
    add_user_config(box, '[security]\nenv_pass = ["ZAI_API_KEY", "OPENAI_API_KEY"]\n')
    only_args_run(box, "codex")
    # as for any provider run: a provider key comes back, a Claude or OpenAI login never does
    assert got_by_child(box) == set(UNLISTED) | {"MYCORP_SECRET", "ZAI_API_KEY"}


def test_an_env_table_gives_a_login_the_args_name_back(box):
    """The way to keep `env_key="OPENAI_API_KEY"` working for such a provider: name it in its own env table."""
    add_user_config(box, f'[providers.mine]\n{PRICE}agent = "codex"\n' 'env = { OPENAI_API_KEY = "$OPENAI_API_KEY" }\n'
                         'args = ["-c", \'model_provider="mine"\', "-c", \'model_providers.mine.env_key="OPENAI_API_KEY"\']\n')
    r = box.ccx("run", "--from", "user", "--provider", "mine", "--model", "some-model", "--mode", "read",
                "--no-escalate", "--no-fallback", "x", env=CALLER)
    assert r.returncode == 0, r.stdout + r.stderr
    assert got_by_child(box) == set(UNLISTED) | {"OPENAI_API_KEY"}


@pytest.mark.parametrize("passed", [False, True])
def test_a_listed_key_named_only_in_the_codex_config_is_withheld_without_an_env_table(box, passed):
    """What it is today (#952 review): such a provider is cleaned up like any provider run, which does not read the
    person's Codex config.toml; the name has to be in its env table (a provider key also passes with env_pass)."""
    codex_config(box.home_codex, "".join(f'[model_providers.{who}]\nenv_key = "{name}"\n' for who, name in
                                         (("one", "ZAI_API_KEY"), ("two", "OPENAI_API_KEY"), ("three", "MYCORP_SECRET"))))
    add_user_config(box, f"""[providers.mine]
{PRICE}agent = "codex"
args = ["-c", 'model_provider="one"']
""")
    if passed:
        add_user_config(box, """[security]
env_pass = ["ZAI_API_KEY", "OPENAI_API_KEY"]
""")
    r = box.ccx("run", "--from", "user", "--provider", "mine", "--model", "some-model", "--mode", "read",
                "--no-escalate", "--no-fallback", "x", env={**CALLER, "MYCORP_SECRET": "fake-MYCORP_SECRET"})
    assert r.returncode == 0, r.stdout + r.stderr
    # a name on no list stays either way
    assert got_by_child(box) == set(UNLISTED) | {"MYCORP_SECRET"} | ({"ZAI_API_KEY"} if passed else set())
