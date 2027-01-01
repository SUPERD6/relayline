"""Which environment variables are whose login, and what a sub-agent's process does not get.

One table for delegate._child_env (provider runs, #907; native sub-agents, #909), for subscription_env and for the
acceptance check (for_check), so they cannot drift apart. It works on names, compared ignoring case (Windows does).
The only values it reads are CODEX_HOME / USERPROFILE / HOME, to find Codex's config.toml; what it passes on
(security.env_pass) keeps its value unread. From that file only variable names, which provider is selected, and whether it signs in with OpenAI's sign-in
and at which host (codex_login_note) are taken.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from .config import check_names, config_values, load_config, provider_has_url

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

# What each native CLI keeps of the list (for_native)
NATIVE_OWN = {"claude": CLAUDE_LOGIN + SHARED_LOGIN + CLAUDE_ROUTE, "codex": OPENAI_LOGIN + OPENAI_ROUTE,
              "dsh": ("DEEPSEEK_API_KEY",), "gemini": GEMINI_LOGIN}

# the way into the lead's open conversation: Claude Code's inbox (ccx/wake.py), and the address and token Antigravity gives
# its own commands (1.6.7). Never handed to an AI that ccx starts, switch or not
INBOX = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")
# Antigravity's word that it runs a command is looked at before Claude Code's or Codex's (lead.lead_identity): what ccx starts
# from there is somebody else, so it does not get it
FROM_AGY = ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID")

# Frozen: what a provider run lost before #907, still what it loses with [security] env_scrub = false. Do not add
# names here; add them to the groups above.
HOST_AUTH = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
             "CLAUDE_CODE_OAUTH_SCOPES", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH", "CLAUDE_CODE_MESSAGING_TOKEN",
             "USE_LOCAL_OAUTH", "USE_STAGING_OAUTH", "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")

# Codex's two Bedrock provider ids; the page gives one API-key variable (learn.chatgpt.com/docs/amazon-bedrock,
# read 2026-12-08)
CODEX_BEDROCK = ("amazon-bedrock", "amazon-bedrock-runtime")


# hint(): a Claude or OpenAI login or address of the caller's is never named. security.env_pass cannot give these
# back to a provider run, or to Claude under a provider lead, either: that would send them to a third party (#845)
NEVER_SUGGESTED = frozenset(CLAUDE_LOGIN + SHARED_LOGIN + CLAUDE_ROUTE + OPENAI_LOGIN + OPENAI_ROUTE)
# hint(): run kinds a missing variable plainly did not cause
UNRELATED_KINDS = frozenset(("quota", "capacity", "timeout", "env", "user_stopped", "interrupted", "killed",
                             "over_budget", "max_usd", "model", "split", "needs_write", "error"))

# subscription_env: besides these suffixes and every name above
SUBSCRIPTION_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN", "_BASE_URL")
SUBSCRIPTION_OLD = (*HOST_AUTH, "CLAUDECODE", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_USE_BEDROCK",
                    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


def check(cfg: dict) -> None:
    """Before anything runs: a switch that is not a boolean is a configuration error, not a guess."""
    security = cfg.get("security") or {}
    if not isinstance(security.get("env_scrub", True), bool):
        raise ValueError("security.env_scrub must be true or false")
    check_names(security.get("env_pass", []))


def scrub_on(cfg: dict) -> bool:
    """[security] env_scrub; only a real false turns it off."""
    return (cfg.get("security") or {}).get("env_scrub", True) is not False


def pass_names(cfg: dict) -> set[str]:
    """[security] env_pass (upper case), the lead's inbox never among them."""
    return {str(n).upper() for n in (cfg.get("security") or {}).get("env_pass") or []} - set(INBOX)


def _table_names(data: dict) -> set[str]:
    """The names (upper case) the model_providers tables in `data` read a key or a header from."""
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


def _override(arg: str, wanted: str) -> dict:
    """One `-c key=value` argument as a table, when its key starts with `wanted`; else {}."""
    for prefix in ("--config=", "-c"):
        if arg.startswith(prefix):
            arg = arg[len(prefix):]
            break
    key, sep, value = arg.partition("=")
    if not sep or not key.strip().startswith(wanted):
        return {}
    try:
        return tomllib.loads(arg)
    except tomllib.TOMLDecodeError:          # Codex takes a value that is not TOML as a plain string
        try:
            return tomllib.loads(f"{key}={json.dumps(value.strip())}")
        except tomllib.TOMLDecodeError:
            return {}


def _override_names(arg: str) -> set[str]:
    """The variable names one `-c model_providers.<id>.env_key=...` / `env_http_headers=...` argument points at."""
    return _table_names(_override(arg, "model_providers"))


def args_key_names(provider: dict) -> set[str]:
    """Names (upper case) a provider's `args` tell Codex to read a key or a header from."""
    return set().union(*(_override_names(str(a)) for a in provider.get("args") or []))


def override_values(provider: dict, field: str) -> list[str]:
    """What a provider's `args` set `field` of its Codex model_providers table to."""
    tables = [t for a in provider.get("args") or [] if isinstance(got := _override(str(a), "model_providers").get(
        "model_providers"), dict) for t in got.values()]
    return [str(t[field]) for t in tables if isinstance(t, dict) and field in t]


def provider_key_names(cfg: dict) -> set[str]:
    """Every provider's key variables (upper case): the shipped ones, any "$NAME" a [providers.*] env table puts
    into a *_API_KEY / *_AUTH_TOKEN variable (so an address like $DASHSCOPE_ANTHROPIC_BASE_URL is not one), and
    what their args point Codex at."""
    names = set(PROVIDER_KEYS)
    for provider in (cfg.get("providers") or {}).values():
        if not isinstance(provider, dict):              # named in words where it is used
            continue
        for target, value in (provider.get("env") or {}).items():
            value = str(value)
            if target.upper().endswith(("_API_KEY", "_AUTH_TOKEN")) and value.startswith("$") and value[1:]:
                names.add(value[1:].upper())
        names |= args_key_names(provider)
    return names


def module_key_names() -> set[str]:
    """What the modules that are on log in with: each gets its own (for_native), nobody else gets it."""
    from .config import MODULES
    return {k for m in MODULES.values() for k in m["login_env"]}


def login_names(cfg: dict) -> set[str]:
    """Every variable on the list (upper case), the inbox ones aside."""
    return {*CLAUDE_LOGIN, *SHARED_LOGIN, *CLAUDE_ROUTE, *OPENAI_LOGIN, *OPENAI_ROUTE, *GEMINI_LOGIN,
            *provider_key_names(cfg), *module_key_names()}


def for_questions(agent: str) -> dict | None:
    """The environment `agent` is asked its version and login in: a module without anyone else's login and without the
    variables its file leaves out, the others without the modules'. None = this process's own: no module is on."""
    from .config import MODULES, load_config
    if not MODULES:
        return None
    own, drop, passed = MODULES.get(agent), module_key_names(), set()
    try:
        cfg = load_config()
        passed = pass_names(cfg)
    except (OSError, ValueError):               # reported where a run starts; here the shipped names are enough
        cfg = {}
    if own:
        drop = (login_names(cfg) - set(own["login_env"]) - passed) | set(own["env_off"]) | set(INBOX)
    else:
        drop -= {*NATIVE_OWN.get(agent, ()), *passed}
    return {k: v for k, v in os.environ.items() if k.upper() not in drop}


def for_provider(env: dict, cfg: dict, agent: str | None) -> dict:
    """The caller's environment as a provider run starts from it: without anyone's login. The provider's own env
    table is laid over the result by the caller, and a variable its own args name stays (unless HOST_AUTH already
    removed it before #907: naming it must not bring it back). security.env_pass gives back Gemini and provider
    keys, never a Claude or OpenAI login or address."""
    if not scrub_on(cfg):
        return {k: v for k, v in env.items() if k not in HOST_AUTH}
    own = args_key_names((cfg.get("providers") or {}).get(agent) or {}) - set(HOST_AUTH)
    drop = (login_names(cfg) | set(HOST_AUTH) | set(INBOX)) - own - (pass_names(cfg) - NEVER_SUGGESTED)
    return {k: v for k, v in env.items() if k.upper() not in drop}


def passed_back(before: dict, cfg: dict) -> dict:
    """What security.env_pass gives a Claude sub-agent of a provider lead back, after subscription_env: the
    same limit as for a provider run."""
    if not scrub_on(cfg):
        return {}
    wanted = pass_names(cfg) - NEVER_SUGGESTED - {"CLAUDECODE", "CLAUDE_CODE_SIMPLE"}
    return {k: v for k, v in before.items() if k.upper() in wanted}


def _codex_home(env: dict) -> Path:
    if home := env.get("CODEX_HOME"):
        return Path(home)
    user = env.get("USERPROFILE" if os.name == "nt" else "HOME")
    return (Path(user) if user else Path.home()) / ".codex"


def _codex_user_config(env: dict, warn: bool = True, file: str = "config.toml") -> tuple[dict, str | None]:
    """(the person's own Codex config.toml as the child would find it, a note when it was not read). The task
    directory's .codex/config.toml is never read: a task repo must not widen what its sub-agent gets."""
    folder = _codex_home(env)
    if not folder.is_absolute():                     # it would resolve inside the task directory
        return {}, "Codex config.toml not read for env_key names: CODEX_HOME or the home folder is a relative path"
    path = folder / file
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig")), None
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as e:               # the path and the kind only: never what the file says
        note = f"Codex config {path} not read for env_key names ({type(e).__name__})"
        if warn:
            print(f"ccx: warning: {note}; a listed variable it names is withheld (security.env_pass passes one)",
                  file=sys.stderr, flush=True)
        return {}, note


def _codex_selected(data: dict, overrides: list[str]) -> str | None:
    """The model_provider a Codex run uses: the command line's, else its profile's, else the config's own."""
    selected = data.get("model_provider")
    profiles, current = data.get("profiles"), data.get("profile")       # before Codex 0.134
    profile = profiles.get(current) if isinstance(profiles, dict) and isinstance(current, str) else None
    if isinstance(profile, dict):
        selected = profile.get("model_provider", selected)
    for value in overrides:
        selected = _override(value, "model_provider").get("model_provider", selected)
    return selected


def codex_login_note(name: str, env: dict, argv: list[str]) -> str | None:
    """One line for the person when provider `name` runs Codex on an OpenAI sign-in: which one, and where it is sent
    (#954). Their own table or the config in its folder says so; it is not refused. None: it has a key of its own, or
    none, or Codex will not take what is written (codex-cli 0.178.0, 2026-12-23: requires_openai_auth sends the sign-in
    to base_url; env_key and experimental_bearer_token come first, and CODEX_API_KEY before the one in the folder)."""
    overrides = config_values(argv)
    files = [] if "--ignore-user-config" in argv else ["config.toml", *(f"{n}.config.toml" for n in _codex_profile(argv))]
    read = [_codex_user_config(env, False, f) for f in files]
    unread = any(note for _, note in read)
    data = [d for d, _ in read]
    selected = _codex_selected({k: v for d in data for k, v in d.items()}, overrides) or "openai"
    if not isinstance(selected, str):
        return None
    if selected == "openai":
        urls = [d.get("openai_base_url") for d in (*data, *(_override(v, "openai_base_url") for v in overrides))]
        url = next((u for u in reversed(urls) if u), None)
    else:
        table = {}
        for found in (*data, *(_override(v, "model_providers") for v in overrides)):
            tables = found.get("model_providers")
            one = tables.get(selected) if isinstance(tables, dict) else None
            table.update(one if isinstance(one, dict) else {})
        if table.get("requires_openai_auth") is not True or table.get("env_key") or table.get("experimental_bearer_token"):
            return None
        url = table.get("base_url")
    login = ("key in CODEX_API_KEY" if any(k.upper() == "CODEX_API_KEY" and v for k, v in env.items()) else
             f"sign-in in {_codex_home(env)}")
    where = _host(url) if url else None if unread else "OpenAI"
    return (f"provider {name} uses the OpenAI {login} and sends it to {where or 'the address in its settings'}; "
            "for a key of its own instead, set env_key in its model_providers table")


def _codex_profile(argv: list[str]) -> list[str]:
    """The profile a Codex command line names (its settings are in <name>.config.toml, over config.toml), or nothing."""
    names, items = [], (str(a) for a in argv)
    for arg in items:
        if arg in ("-p", "--profile"):
            names.append(next(items, ""))
        elif arg.startswith("--profile="):
            names.append(arg.removeprefix("--profile="))
        elif arg.startswith("-p"):
            names.append(arg.removeprefix("-p").removeprefix("="))
    return names[-1:]


def _host(url) -> str | None:
    """The host and port of an address, and nothing else it may hold; None when it cannot be told apart from that."""
    try:
        parts = urlsplit(str(url))
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname or "@" in parts.path + parts.query + parts.fragment:   # a password with / ? # not escaped
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{host}:{port}" if port else host


def _secrets(cfg: dict) -> set[str]:
    """The logins on the list (upper case), without the addresses and switches."""
    keys = {*CLAUDE_LOGIN, *SHARED_LOGIN, *OPENAI_LOGIN, *GEMINI_LOGIN, *provider_key_names(cfg), *module_key_names()}
    return keys - set(CLAUDE_ROUTE) - set(OPENAI_ROUTE)


def for_check(env: dict, cfg: dict) -> tuple[dict, list[str]]:
    """(the environment ccx runs an acceptance command with, the names taken out): it runs code a sub-agent wrote, so it
    gets no vendor's login, the sub-agent's own neither. security.env_pass gives one back."""
    if not scrub_on(cfg):
        return env, []
    drop = (_secrets(cfg) | set(INBOX)) - pass_names(cfg)
    out = {k: v for k, v in env.items() if k.upper() not in drop}
    return out, sorted(k for k in env.keys() - out.keys() if k.upper() not in INBOX)


_NO_LOGIN = re.compile(r"api[ _-]?key|unauthori[sz]ed|authenticat|credential|\b401\b", re.I)


def check_hint(names: list[str], output: str, cfg: dict | None, passed: bool = False) -> tuple[str, str]:
    """What a check says about the logins it did not get: (for its output, which a sub-agent may read again: only when a
    failed one names a variable; for the receipt, with how to pass one). Both "" unless the output is about one."""
    said = [n for n in names if re.search(rf"\b{re.escape(n)}\b", output, re.I)]
    if not names or not said and (passed or not _NO_LOGIN.search(output)):
        return "", ""
    took = f"{', '.join(said or names)}: ccx takes AI logins out of an acceptance command's environment"
    if NEVER_SUGGESTED.intersection(n.upper() for n in said or names):
        how = ("add its name to security.env_pass (`ccx config set` replaces the whole list: keep what is already there; "
               "sub-agents get what is on it too)")
    else:
        how = _pass_advice(set(said or names), cfg)
    how = "If you know this check needs one: " + re.sub(r"^if the task needs one[:,] ", "", how)
    if passed:
        return "", f"this check passed without {took}, and its output names it: a test may have been skipped. {how}"
    if not said:
        return "", f"this check may have failed for want of {took}, so the code need not be at fault. {how}"
    return f"ccx: this check ran without {took}", (
        f"this check failed without {took}, so the code need not be at fault. {how}")


def codex_names(env: dict, argv: list[str]) -> tuple[set[str], str | None]:
    """(names a native Codex run is set up to read, a note): env_key / env_http_headers of every provider in the
    person's config.toml and on the command line, and the Bedrock token when the selected provider is Bedrock.
    With --ignore-user-config in the argv Codex does not use that file, so neither does this."""
    data, note = ({}, None) if "--ignore-user-config" in argv else _codex_user_config(env)
    overrides = config_values(argv)
    names = _table_names(data) | args_key_names({"args": overrides})
    if _codex_selected(data, overrides) in CODEX_BEDROCK:
        names |= set(SHARED_LOGIN)
    return names, note


def for_native(env: dict, cfg: dict, cli: str, argv: list[str] | None = None,
               keep=()) -> tuple[dict, str | None]:
    """(a native sub-agent's environment, a note): the other vendors' logins removed, addresses and switches left
    alone. `keep`: names ccx set for this run itself. A CLI this table does not know keeps nothing of the list."""
    if cli in NATIVE_OWN:
        drop = _secrets(cfg) - set(NATIVE_OWN[cli])
    else:
        from .config import MODULES
        drop = login_names(cfg) - set((MODULES.get(cli) or {}).get("login_env") or ())     # shown when it was turned on
    drop -= pass_names(cfg) | {str(k).upper() for k in keep}
    note = None
    if cli == "codex" and any(k.upper() in drop for k in env):     # read the config only when something is at stake
        named, note = codex_names(env, argv or [])
        drop -= named
    drop |= set(INBOX)
    return {k: v for k, v in env.items() if k.upper() not in drop}, note


def for_subscription(env: dict, cfg: dict) -> dict:
    """The environment for a CLI on its own login: no API endpoint or credential of the lead's."""
    drop = login_names(cfg) | set(SUBSCRIPTION_OLD) | set(INBOX)
    return {k: v for k, v in env.items()
            if k.upper() not in drop and not k.upper().endswith(SUBSCRIPTION_SUFFIXES)}


def subscription_env(env: dict, scrub: bool = True, cfg: dict | None = None) -> dict:
    """Use the CLI's own login, without inherited API endpoints or credentials from the lead: the suffixes and
    every name on the list (the table above, #907). scrub=False ([security] env_scrub): the set before #907."""
    if not scrub:
        return {k: v for k, v in env.items()
                if k not in SUBSCRIPTION_OLD and not k.endswith(SUBSCRIPTION_SUFFIXES)}
    if cfg is None:
        cfg = load_config()
    return for_subscription(env, cfg)


def _provider_url(url: str | None, env: dict | None = None) -> bool:
    """Is this ANTHROPIC_BASE_URL one of the configured providers' endpoints? `env` expands "$NAME" addresses."""
    if not url:
        return False
    provs = (load_config().get("providers") or {}).values()
    return any(provider_has_url(pv, url, env) for pv in provs)


def off_provider_lead(env: dict, cfg: dict) -> dict | None:
    """The lead is Claude Code on a provider's model (DeepSeek): a Claude process it starts (a sub-agent, or the new
    lead of `ccx relay continue`) must reach Anthropic, not inherit the lead's endpoint and key. None when the
    caller's address is no provider's."""
    if not _provider_url(env.get("ANTHROPIC_BASE_URL"), env):
        return None
    out = subscription_env(env, scrub=scrub_on(cfg), cfg=cfg)
    out.update(passed_back(env, cfg))
    return out


def withheld(before: dict, after: dict, child: dict) -> list[str]:
    """Names a scrub removed (`before` -> `after`) that the child (`child`) did not get back, sorted. The inbox and
    the lead's own identity markers are not logins and are removed from every child anyway."""
    quiet = {*INBOX, "CLAUDECODE", "CLAUDE_CODE_SIMPLE"}
    present = {k.upper() for k in child}
    return sorted(k for k in before.keys() - after.keys() if k.upper() not in present | quiet)


def _pass_advice(names: set, cfg: dict | None) -> str:
    """How to pass `names` on: the whole new list, since `ccx config set` replaces it. No command when the current
    list is unknown (`cfg` None: unreadable settings) or is not a list of names: it would be a wrong one."""
    try:
        current = (cfg.get("security") or {}).get("env_pass", [])
        check_names(current)
    except (AttributeError, ValueError):
        return "security.env_pass could not be read, so no command is suggested"
    if any(n.upper() in NEVER_SUGGESTED for n in current):      # printing the list would name a login
        return ("if the task needs one, add its name to security.env_pass (`ccx config set` replaces the whole list: "
                "keep what is already there)")
    value = ";".join(dict.fromkeys([*current, *sorted(names)]))
    return (f"if the task needs one: `ccx config set security.env_pass \"{value}\"` (leave out what it does not "
            f"need; every sub-agent gets what is on that list)")


def hint(record: dict, cfg: dict | None = None) -> str:
    """What the receipt of a run that did not finish says about withheld variables, over all its attempts (after a
    fallback the one that matters is the provider's). "" when there is nothing to say. `attempts`: as ledger.attempts_of
    gives them, a damaged record's may be anything (#1140).

    Only Gemini and provider keys are named: never a Claude or OpenAI login or address of the caller's, which the
    text would be telling the person to send to a third party (#845). For a Claude sub-agent under a provider lead
    only those it got before #907 are named (none with the shipped providers)."""
    if record.get("kind") in UNRELATED_KINDS:
        return ""
    providers: dict[str, set] = {}
    native: dict[str, set] = {}
    claude: set = set()
    for attempt in record.get("attempts") or ():
        names = [n for n in attempt.get("env_withheld") or [] if n.upper() not in NEVER_SUGGESTED]
        agent = attempt.get("agent")
        # an attempt recorded before #909 has no env_rule: only these two cases were scrubbed then
        rule = attempt.get("env_rule") or ("lead_on_provider" if agent == "claude" else "provider")
        if rule == "lead_on_provider":
            claude.update(n for n in names
                          if n not in SUBSCRIPTION_OLD and not n.endswith(SUBSCRIPTION_SUFFIXES))
        elif names:
            (native if rule == "native" else providers).setdefault(agent, set()).update(names)
    said = [f"ccx did not pass these variables to the {agent} run: {', '.join(sorted(names))}; if the task needs one, "
            f"add it to [providers.{agent}.env] in your tiers.toml as NAME = \"$NAME\" (what you add there goes to "
            f"that provider's server)" for agent, names in providers.items()]
    if native:
        names = set().union(*native.values())
        said.append(f"ccx did not pass these variables to the {', '.join(native)} sub-agent: "
                    f"{', '.join(sorted(names))}; {_pass_advice(names, cfg)}")
    if claude:
        said.append(f"ccx did not pass these variables to this Claude sub-agent (its lead runs on a provider): "
                    f"{', '.join(sorted(claude))}; {_pass_advice(claude, cfg)}")
    return "; ".join(said)
