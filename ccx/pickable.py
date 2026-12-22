"""Which AI tools on this machine may be given work, and which of them `--to auto` takes: installed, with a model, a
provider with its key. `ccx run`, `ccx agents`, `ccx doctor` and `ccx setup` ask here, so they never disagree."""
from __future__ import annotations

import os

from . import tiermodels
from .config import DELEGATE_AGENTS, paths
from .runners import find_bin


def installed_agents() -> list[str]:
    """Routing only considers agents whose CLI is actually on this machine (auto-discovery)."""
    return [a for a in DELEGATE_AGENTS if find_bin(a)]


def auto_agents(cfg: dict, found: list[str], tier: str | None = None) -> list[str]:
    """Those of the installed agents ccx may pick on its own (agents.has_model): for one tier, or for any."""
    from .agents import has_model
    return [a for a in found if has_model(a, cfg, tier)]


def provider_agents(cfg: dict) -> list[str]:
    """Provider agents (e.g. deepseek) whose key is set and whose CLI is installed."""
    out = []
    for name, pv in (cfg.get("providers") or {}).items():
        keys = [str(v)[1:] for v in (pv.get("env") or {}).values() if str(v).startswith("$")]
        if find_bin(pv.get("agent", "claude")) and all(os.environ.get(k) for k in keys):
            out.append(name)
    return out


def auto_installed(cfg: dict) -> tuple[list[str], list[str]]:
    """The installed agents `--to auto` may pick by itself, in two groups: (the installed ones of
    agents.auto_routed(), the other installed ones that can work on a subscription and have a model). auto_pool picks
    from the first, else the second; `ccx doctor` asks the same question (one of them non-empty = ccx can take
    work here), so the two never disagree (#1199)."""
    from .agents import NAMES, auto_routed, get
    routed = list(auto_routed())
    have = auto_agents(cfg, installed_agents())
    pool = [ag for ag in routed if ag in have]
    rest = [ag for ag in have if ag not in routed and ag in NAMES
            and get(ag).can_work and not get(ag).pay_per_token]
    return pool, rest


def auto_pool(cfg: dict | None = None) -> tuple[list[str], str | None]:
    """Who `--to auto` may pick by itself on this machine, and a line for the person when an installed agent is
    left out or used in place of the usual ones (#1199). The installed agents of agents.auto_routed() (they can work
    and ccx reads their quota); when none of those is installed, the installed agents that can work on a
    subscription. Never one that ships no model while the tiers table gives it none (agents.has_model): it is neither
    picked nor suggested. Nothing installed at all: auto_routed() as it was, so the error names the usual CLI."""
    from .agents import auto_routed
    if cfg is None:
        from .config import load_config, paths
        cfg = load_config(paths())
    routed = list(auto_routed())
    pool, rest = auto_installed(cfg)
    if pool:
        if not rest or len(pool) == len(routed):
            return pool, None
        alt, one = rest[0], len(pool) == 1
        return pool, (f"--to auto picks {pool[0] if one else 'among ' + ', '.join(pool)}: ccx reads "
                      f"{'its' if one else 'their'} quota, not {alt}'s. To use {alt}, name it: --to {alt}; or keep "
                      f"it for building: ccx roles set build {alt}:auto, then ccx run --role build")
    if rest:
        return rest, (f"only {', '.join(rest)} installed: --to auto uses it, though ccx cannot read its quota "
                      "(quota does not steer the pick)")
    return routed, None


def _target(to: str, caller: str, pool: list[str] | None = None) -> str:
    """The agent `--to auto` starts from before quota and readiness have their say: the first of `pool` (default:
    auto_pool()) made by another vendor than the caller, else the first of the pool. With Codex and Claude Code both
    installed: codex, or claude when the caller is codex (#1199 keeps that)."""
    if to != "auto":
        return to
    from .agents import same_vendor
    pool = auto_pool()[0] if pool is None else pool
    other = [ag for ag in pool if not same_vendor(ag, caller)]
    return (other or pool or ["codex"])[0]


def _agent_of_model(model: str, cfg: dict | None = None) -> str | None:
    """Whose model a bare name is: the [tiers] column that has it, else a guess from how the name starts."""
    named = tiermodels.agent_of(cfg or {}, model)
    if named:
        return named
    from . import modeltable                        # a name `ccx models use` replaced is still its tool's; as in
    was = [a for a, olds in modeltable.in_use(paths()).items()                # agent_of, never a tool paid per token
           if model in olds and a in tiermodels.named()]
    if len(was) == 1:
        return was[0]
    m = model.lower()
    if m.startswith(("gpt", "o3", "o4", "codex")):
        return "codex"
    if m.startswith(("claude", "haiku", "sonnet", "opus")):
        return "claude"
    if m.startswith(("gemini", "flash", "pro")) or m in ("flash-lite", "auto"):
        return "gemini"
    return None
