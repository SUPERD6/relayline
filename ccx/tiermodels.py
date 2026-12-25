"""The model names ccx's own code needs, read from [tiers] (#919 B4): change the table, not the code.

FALLBACK is the only copy of those names in code. It is used for a row that is missing or has the wrong type, never
as an error; its values are the ones config/tiers.toml ships.
"""
from __future__ import annotations

from .config import TIER_ORDER

FALLBACK = {"claude": {"T1": "haiku", "T2": "sonnet", "T3": "opus", "T4": "opus"},
            "codex": {"T1": "gpt-6-luna", "T2": "gpt-6.1-sol", "T3": "gpt-6.1-sol", "T4": "gpt-6-astra"}}


def named() -> tuple[str, ...]:
    """The columns of [tiers] that `agent_of` reads: every subscription tool's (an adapter not billed per token), in
    the order of the list of agents, so a new tool's column counts without an edit here (#1199). Not dsh's: `--model
    deepseek-flash` without --to is not taken as dsh's. Nor a module's that nobody tried with an account: only a person
    picks that one, by its name."""
    from .agents import all_adapters, not_proven
    return tuple(a.name for a in all_adapters() if not a.pay_per_token and not not_proven(a.name))


def load(p) -> dict:
    """The merged config, or {} (every name falls back) when a file can't be read."""
    from .config import load_config
    try:
        return load_config(p)
    except (OSError, ValueError):       # a TOML or encoding error is a ValueError
        return {}


def _row(cfg: dict, tier: str, agent: str) -> dict:
    t = cfg.get("tiers") if isinstance(cfg, dict) else None
    t = t.get(tier) if isinstance(t, dict) else None
    row = t.get(agent) if isinstance(t, dict) else None
    return row if isinstance(row, dict) else {}


def _text(row: dict, key: str) -> str:
    v = row.get(key)
    return v.strip() if isinstance(v, str) else ""


def model(cfg: dict, tier: str, agent: str) -> str:
    """[tiers.<tier>] <agent>.model, for claude and codex."""
    return _text(_row(cfg, tier, agent), "model") or FALLBACK[agent][tier]


def ladder(cfg: dict) -> dict[str, list[str]]:
    """Each subscription's models, strongest first: T4 down to T1, a repeated one once."""
    return {a: list(dict.fromkeys(model(cfg, t, a) for t in ("T4", "T3", "T2", "T1"))) for a in FALLBACK}


def agent_of(cfg: dict, name: str) -> str | None:
    """The agent whose column has exactly this model; None when none does, or when columns of different vendors do
    (a name two makers share says nothing about whose it is). Only within one vendor, whose tools can run the same
    models (Gemini CLI and Antigravity CLI), is the one earlier in the list of agents taken, the one that had the name
    before the other was added: adding a tool of that vendor never takes a name away from one that had it. A tool of
    another vendor with the same name in its column makes the name nobody's. A name only in one tool's column is
    that tool's (a name only in the antigravity column is now antigravity's)."""
    from .agents import vendor
    want = name.strip().lower()
    found = [a for a in named() if any(_text(_row(cfg, t, a), "model").lower() == want
                                       for t in ("T1", "T2", "T3", "T4"))]
    return found[0] if want and found and len({vendor(a) for a in found}) == 1 else None


LADDER = ladder({})      # the table as shipped; callers with a config use ladder(cfg)


def _rung_of(agent: str, model: str, ladder: dict | None = None) -> str | None:
    """The rung of `ladder` this model name means, or None."""
    m = (model or "").lower()
    # the longest match: names from a changed table may contain one another ("x-5" and "x-5-mini")
    hits = [r for r in (ladder or LADDER).get(agent, [])
            if r.lower() in m or r.lower().replace(".", "-") in m]
    return max(hits, key=len) if hits else None


def by_name(model: str) -> str | None:
    """Whose model a name in no table is, guessed from how it starts."""
    m = model.lower()
    if m.startswith(("gpt", "o3", "o4", "codex")):
        return "codex"
    if m.startswith(("claude", "haiku", "sonnet", "opus")):
        return "claude"
    if m.startswith(("gemini", "flash", "pro")) or m in ("flash-lite", "auto"):
        return "gemini"
    return None


def whose(p, cfg: dict, model: str) -> str | None:
    """Whose model a bare name is: the [tiers] column that has it, else a guess from how the name starts."""
    from .config import models_in_use
    named_by = agent_of(cfg, model)
    if named_by:
        return named_by
    was = [a for a, olds in models_in_use(p).items()          # a name `ccx models use` replaced is still its tool's; as
           if model in olds and a in named()]                 # in agent_of, never a tool paid per token
    if len(was) == 1:
        return was[0]
    return by_name(model)


def tier_spec(cfg: dict, tier: str, agent: str) -> dict:
    t = cfg["tiers"].get(tier)
    if t is None:
        raise ValueError(f"unknown tier {tier!r}; use one of {TIER_ORDER}")
    if t.get("delegate") is False:
        raise ValueError(f"{tier} ({t.get('label')}) means: do it yourself, don't delegate.")
    spec = t.get(agent)
    if not spec:
        from .agents import model_hint
        raise ValueError(f"tier {tier} has no model configured for {agent}{model_hint(agent)}")
    return spec


def tier_spec_safe(cfg: dict, tier: str, agent: str) -> dict | None:
    try:
        return tier_spec(cfg, tier, agent)
    except ValueError:
        return None
