"""Which AI tool is running this command, and in which of its conversations, read from the environment."""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from contextvars import ContextVar

BEHIND = "CCX_CAUSED_BY"             # who had this command started, told by the ccx that starts it: hand_on, `page` (a button), `ai:NAME` (MCP), `ccx` (its alarm)
_handed_on = os.environ.pop(BEHIND, None)              # taken out: what this command starts was not asked for by anybody
_for: ContextVar[dict | None] = ContextVar("ccx_for", default=None)


def _provider_lead(cli: str, env, cfg: dict | None = None) -> str | None:
    """The [providers] entry this Claude Code / Codex lead is pointed at, so a DeepSeek model behind Claude Code
    counts as DeepSeek. Claude Code: its ANTHROPIC_BASE_URL equals the provider's ("$NAME" read from `env`). Codex:
    config.toml's top-level model_provider is one a provider selects (`-c model_provider=...` given on Codex's own
    command line is not visible to the commands it runs; set CCX_LEAD then)."""
    from .config import codex_home, load_config, provider_has_url
    want = ""
    if cli == "claude":
        want = (env.get("ANTHROPIC_BASE_URL") or "").rstrip("/")
        if not want or "api.anthropic.com" in want:
            return None
    elif cli == "codex":
        import tomllib
        try:
            want = str(tomllib.loads((codex_home() / "config.toml").read_text(encoding="utf-8"))
                       .get("model_provider") or "")
        except (OSError, ValueError):
            return None
        if not want or want == "openai":
            return None
    try:
        provs = (cfg or load_config()).get("providers") or {}
    except Exception:  # noqa: BLE001
        return None
    for name, pv in provs.items():
        if (pv.get("agent") or "claude") != cli:
            continue
        if cli == "claude" and provider_has_url(pv, want, env):
            return name
        if cli == "codex" and f'model_provider="{want}"' in [str(x) for x in pv.get("args") or []]:
            return name
    return None


def _leads_innermost_first() -> list:
    """The adapters that say which variables they set for the commands they run (lead_env), the last added first:
    a tool started from another tool's terminal is the innermost one (dsh before Claude Code before Codex, #1199)."""
    from .agents import all_adapters
    return [ad for ad in reversed(all_adapters()) if ad.lead_env]


def lead_identity(env=None, cfg: dict | None = None) -> str:
    """Who is running this command, from the environment: a tool (claude, codex, dsh, antigravity: any adapter with
    lead_env), the provider behind one (deepseek through Claude Code, deepseek-codex through Codex), or "user" at a
    plain terminal. CCX_LEAD names it outright."""
    env = os.environ if env is None else env
    if env.get("CCX_LEAD"):
        return env["CCX_LEAD"]
    for ad in _leads_innermost_first():
        if any(env.get(k) for k in ad.lead_env):
            return _provider_lead(ad.name, env, cfg) or ad.name
    return "user"


def _terminal(stream) -> bool:
    """`isatty`, but not the empty device of Windows, which says that it is one."""
    if stream is None or not stream.isatty():
        return False
    if os.name != "nt":
        return True
    import ctypes
    import msvcrt
    try:
        handle = msvcrt.get_osfhandle(stream.fileno())
    except (OSError, ValueError, TypeError):                # no file of the system's behind it
        return True
    return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(ctypes.c_ulong())))


def a_person() -> bool:
    """At a terminal, with no agent around it. CCX_LEAD can say an agent is there, not that none is."""
    env = {k: v for k, v in os.environ.items() if k != "CCX_LEAD"}
    return ((os.environ.get("CCX_LEAD") or "user") == "user" and lead_identity(env) == "user"
            and "CCX_PARENT_RUN" not in env and env.get("CCX_ROLE") != "subagent"
            and not int(env.get("CCX_DEPTH") or 0) and _terminal(sys.stdin))


def caused_by() -> str:
    """Whoever is behind this command, in the words of events.jsonl (events.WHO). A note for later, never a permission."""
    if _handed_on in ("page", "ccx"):
        return _handed_on
    if (_handed_on or "").startswith("ai:") or lead_identity() != "user":
        return "ai"
    return "line" if a_person() or _handed_on == "line" else "unknown"


def behind() -> dict:
    """caused_by for a record: `who`, which AI (`by`), and the approval of the person's it went by (`grant`)."""
    said = {"who": caused_by(), **(_for.get() or {})}
    return {**said, "by": (_handed_on or "").partition(":")[2] or lead_identity()} if said["who"] == "ai" else said


def by_connection() -> bool:
    """Did an MCP connection of ccx start this command? It says so in the environment (mcp_jobs)."""
    return (_handed_on or "").startswith("ai:") or bool(os.environ.get("CCX_ASKED_BY"))


def hand_on() -> str:
    """For BEHIND in the environment of a ccx command that this one starts to go on with the same thing."""
    said = behind()
    return f"ai:{said['by']}" if said["who"] == "ai" else said["who"]


@contextmanager
def acting_for(**said):
    """What is written down in here says this of whoever is behind it: the page's own process, or a grant that is used."""
    kept = _for.set({**(_for.get() or {}), **said})
    try:
        yield
    finally:
        _for.reset(kept)


def lead_session_id(caller: str | None = None) -> str | None:
    """The conversation the lead is in right now (its adapter's session_env, set by Claude Code / Codex / dsh for
    the commands they run). The caller's own variable wins: a Codex started from inside Claude Code also inherits
    Claude's. Then the others, the innermost first, as lead_identity checks them."""
    from .agents import NAMES, all_adapters, get
    own = get(caller).session_env if caller in NAMES else ()
    rest = tuple(k for ad in reversed(all_adapters()) for k in ad.session_env if k not in own)
    for k in ("CCX_LEAD_SESSION", *own, *rest):
        if os.environ.get(k):
            return os.environ[k]
    return None
