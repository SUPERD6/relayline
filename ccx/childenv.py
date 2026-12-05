"""Which environment variables are whose login, and what a sub-agent's process does not get.

One table for the provider branch of delegate._child_env and for quota.subscription_env (#907), so the two cannot
drift apart. Names only: nothing here reads a value except to tell "$NAME" apart in a [providers] entry, and names
are compared ignoring case (Windows does).
"""
from __future__ import annotations

import json
import tomllib

CLAUDE_LOGIN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_AWS_API_KEY",
                "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_OAUTH_SCOPES",
                "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH", "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH")
SHARED_LOGIN = ("AWS_BEARER_TOKEN_BEDROCK",)         # Claude, and Codex's built-in amazon-bedrock provider
CLAUDE_ROUTE = ("ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
                "ANTHROPIC_AWS_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL", "ANTHROPIC_FOUNDRY_BASE_URL",
                "ANTHROPIC_GOOGLE_CLOUD_BASE_URL", "ANTHROPIC_FOUNDRY_RESOURCE",     # where Claude goes, not keys
                "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                "CLAUDE_CODE_USE_MANTLE", "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD")
OPENAI_LOGIN = ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN")
OPENAI_ROUTE = ("OPENAI_BASE_URL",)
GEMINI_LOGIN = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
# the shipped providers' keys, kept even when a user's config drops a provider; provider_key_names adds the rest
PROVIDER_KEYS = ("DEEPSEEK_API_KEY", "MOONSHOT_API_KEY", "ZAI_API_KEY", "DASHSCOPE_API_KEY", "OPENROUTER_API_KEY")

# What each native CLI's own login is. Not applied yet: native sub-agents inherit everything until #909.
NATIVE_OWN = {"claude": CLAUDE_LOGIN + SHARED_LOGIN + CLAUDE_ROUTE, "codex": OPENAI_LOGIN + OPENAI_ROUTE,
              "dsh": ("DEEPSEEK_API_KEY",), "gemini": GEMINI_LOGIN}

# the lead's Claude Code inbox (ccx/wake.py): never handed to any child, switch or not
INBOX = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN")

# Frozen: what a provider run lost before #907, still what it loses with [security] env_scrub = false. Do not add
# names here; add them to the groups above.
HOST_AUTH = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
             "CLAUDE_CODE_OAUTH_SCOPES", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH", "CLAUDE_CODE_MESSAGING_TOKEN",
             "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH", "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")

# hint(): a Claude or OpenAI login or address of the caller's is never suggested for a provider's env table
NEVER_SUGGESTED = frozenset(CLAUDE_LOGIN + SHARED_LOGIN + CLAUDE_ROUTE + OPENAI_LOGIN + OPENAI_ROUTE)
# hint(): run kinds a missing variable plainly did not cause
UNRELATED_KINDS = frozenset(("quota", "capacity", "timeout", "env", "user_stopped", "interrupted", "killed",
                             "over_budget", "model", "split", "needs_write"))

# quota.subscription_env: besides these suffixes and every name above
SUBSCRIPTION_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN", "_BASE_URL")
SUBSCRIPTION_OLD = (*HOST_AUTH, "CLAUDECODE", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_USE_BEDROCK",
                    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


def check(cfg: dict) -> None:
    """Before anything runs: a switch that is not a boolean is a configuration error, not a guess."""
    if not isinstance((cfg.get("security") or {}).get("env_scrub", True), bool):
        raise ValueError("security.env_scrub must be true or false")


def scrub_on(cfg: dict) -> bool:
    """[security] env_scrub; only a real false turns it off."""
    return (cfg.get("security") or {}).get("env_scrub", True) is not False


def _override_names(arg: str) -> set[str]:
    """The variable names one `-c model_providers.<id>.env_key=...` / `env_http_headers=...` argument points at."""
    for prefix in ("--config=", "-c"):
        if arg.startswith(prefix):
            arg = arg[len(prefix):]
            break
    key, sep, value = arg.partition("=")
    if not sep or not key.strip().startswith("model_providers"):
        return set()
    try:
        data = tomllib.loads(arg)
    except tomllib.TOMLDecodeError:          # Codex takes a value that is not TOML as a plain string
        try:
            data = tomllib.loads(f"{key}={json.dumps(value.strip())}")
        except tomllib.TOMLDecodeError:
            return set()
    names = set()
    providers = data.get("model_providers")
    for table in providers.values() if isinstance(providers, dict) else ():
        if not isinstance(table, dict):
            continue
        headers = table.get("env_http_headers")
        for name in (table.get("env_key"), *(headers.values() if isinstance(headers, dict) else ())):
            if isinstance(name, str) and name:
                names.add(name.upper())
    return names


def args_key_names(provider: dict) -> set[str]:
    """Names (upper case) a provider's `args` tell Codex to read a key or a header from."""
    return set().union(*(_override_names(str(a)) for a in provider.get("args") or []))


def provider_key_names(cfg: dict) -> set[str]:
    """Every provider's key variables (upper case): the shipped ones, any "$NAME" a [providers.*] env table puts
    into a *_API_KEY / *_AUTH_TOKEN variable (so an address like $DASHSCOPE_ANTHROPIC_BASE_URL is not one), and
    what their args point Codex at."""
    names = set(PROVIDER_KEYS)
    for provider in (cfg.get("providers") or {}).values():
        for target, value in (provider.get("env") or {}).items():
            value = str(value)
            if target.upper().endswith(("_API_KEY", "_AUTH_TOKEN")) and value.startswith("$") and value[1:]:
                names.add(value[1:].upper())
        names |= args_key_names(provider)
    return names


def login_names(cfg: dict) -> set[str]:
    """Every variable on the list (upper case), the inbox ones aside."""
    return {*CLAUDE_LOGIN, *SHARED_LOGIN, *CLAUDE_ROUTE, *OPENAI_LOGIN, *OPENAI_ROUTE, *GEMINI_LOGIN,
            *provider_key_names(cfg)}


def for_provider(env: dict, cfg: dict, agent: str | None) -> dict:
    """The caller's environment as a provider run starts from it: without anyone's login. The provider's own env
    table is laid over the result by the caller, and a variable its own args name stays (unless HOST_AUTH already
    removed it before #907: naming it must not bring it back)."""
    if not scrub_on(cfg):
        return {k: v for k, v in env.items() if k not in HOST_AUTH}
    own = args_key_names((cfg.get("providers") or {}).get(agent) or {}) - set(HOST_AUTH)
    drop = (login_names(cfg) | set(HOST_AUTH) | set(INBOX)) - own
    return {k: v for k, v in env.items() if k.upper() not in drop}


def for_subscription(env: dict, cfg: dict) -> dict:
    """The environment for a CLI on its own login: no API endpoint or credential of the lead's."""
    drop = login_names(cfg) | set(SUBSCRIPTION_OLD) | set(INBOX)
    return {k: v for k, v in env.items()
            if k.upper() not in drop and not k.upper().endswith(SUBSCRIPTION_SUFFIXES)}


def withheld(before: dict, after: dict, child: dict) -> list[str]:
    """Names a scrub removed (`before` -> `after`) that the child (`child`) did not get back, sorted. The inbox and
    the lead's own identity markers are not logins and are removed from every child anyway."""
    quiet = {*INBOX, "CLAUDECODE", "CLAUDE_CODE_SIMPLE"}
    present = {k.upper() for k in child}
    return sorted(k for k in before.keys() - after.keys() if k.upper() not in present | quiet)


def hint(record: dict) -> str:
    """What the receipt of a run that did not finish says about withheld variables, over all its attempts (after a
    fallback the one that matters is the provider's). "" when there is nothing to say.

    For a provider run only Gemini and provider keys are named: never a Claude or OpenAI login or address of the
    caller's, which the text would be telling the person to send to a third party (#845). For a Claude sub-agent
    under a provider lead the names are those it got before #907; nothing passes them back yet."""
    if record.get("kind") in UNRELATED_KINDS:
        return ""
    providers: dict[str, set] = {}
    claude: set = set()
    for attempt in record.get("attempts") or []:
        names = attempt.get("env_withheld") or []
        if attempt.get("agent") == "claude":      # the two scrubbed cases: a provider run, or Claude under its lead
            claude.update(n for n in names
                          if n not in SUBSCRIPTION_OLD and not n.endswith(SUBSCRIPTION_SUFFIXES))
        else:
            providers.setdefault(attempt.get("agent"), set()).update(
                n for n in names if n.upper() not in NEVER_SUGGESTED)
    said = [f"ccx did not pass these variables to the {agent} run: {', '.join(sorted(names))}; if the task needs one, "
            f"add it to [providers.{agent}.env] in your tiers.toml as NAME = \"$NAME\" (what you add there goes to "
            f"that provider's server)" for agent, names in providers.items() if names]
    if claude:
        said.append(f"ccx did not pass these variables to this Claude sub-agent (its lead runs on a provider): "
                    f"{', '.join(sorted(claude))}; no setting passes them yet (security.env_pass is planned in #909, "
                    f"and not for Anthropic or OpenAI logins)")
    return "; ".join(said)
