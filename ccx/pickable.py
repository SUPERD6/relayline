"""Which AI tools on this machine may be given work, and which of them `--to auto` takes: installed, with a model, a
provider with its key. `ccx run`, `ccx agents`, `ccx doctor` and `ccx setup` ask here, so they never disagree."""
from __future__ import annotations


from . import tiermodels
from .config import DELEGATE_AGENTS, paths, provider_ready
from .agents import find_bin


def installed_agents() -> list[str]:
    """Routing only considers agents whose CLI is actually on this machine (auto-discovery)."""
    return [a for a in DELEGATE_AGENTS if find_bin(a)]


def auto_agents(cfg: dict, found: list[str], tier: str | None = None) -> list[str]:
    """Those of the installed agents ccx may pick on its own (agents.has_model): for one tier, or for any. Never one
    billed per token: the person names that one."""
    from .agents import get, has_model
    return [a for a in found if has_model(a, cfg, tier) and not get(a).pay_per_token]


def provider_agents(cfg: dict) -> list[str]:
    """Provider agents (e.g. deepseek) whose key is set and whose CLI is installed."""
    out = []
    for name, pv in (cfg.get("providers") or {}).items():
        if isinstance(pv, dict) and find_bin(pv.get("agent", "claude")) and provider_ready(cfg, name):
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
    rest = [ag for ag in have if ag not in routed and ag in NAMES and get(ag).can_work]
    return pool, rest


def auto_pool(cfg: dict | None = None) -> tuple[list[str], str | None]:
    """Who `--to auto` may pick by itself on this machine, and a line for the person when an installed agent is
    left out or used in place of the usual ones (#1199). The installed agents of agents.auto_routed() (they can work
    and ccx reads their quota); when none of those is installed, the installed agents that can work on a
    subscription. Never one that ships no model while the tiers table gives it none (agents.has_model): it is neither
    picked nor suggested. Nothing installed at all: the ones whose path is mistyped (#1586), else auto_routed(), so the error
    names the CLI to put right."""
    from .agents import auto_routed, get_it, wrong_bin
    if cfg is None:
        from .config import load_config, paths
        cfg = load_config(paths())
    routed = list(auto_routed())
    pool, rest = auto_installed(cfg)
    wrong = [ag for ag in routed if wrong_bin(ag)]          # a mistyped path must not change who works unsaid (#1586)
    note = f"--to auto leaves out {', '.join(wrong)}: {'; '.join(get_it(ag) for ag in wrong)}" if wrong else None

    def with_note(said: str | None) -> str | None:
        return ". ".join(x for x in (note, said) if x) or None
    if pool:
        if not rest or len(pool) == len(routed):
            return pool, note
        alt, one = rest[0], len(pool) == 1
        return pool, with_note(f"--to auto picks {pool[0] if one else 'among ' + ', '.join(pool)}: ccx reads "
                      f"{'its' if one else 'their'} quota, not {alt}'s. To use {alt}, name it: --to {alt}; or keep "
                      f"it for building: ccx roles set build {alt}:auto, then ccx run --role build")
    if rest:
        return rest, with_note(f"only {', '.join(rest)} installed: --to auto uses it, though ccx cannot read its quota "
                      "(quota does not steer the pick)")
    return wrong or routed, None           # the refusal of the first one says what is wrong with its path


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
    return tiermodels.whose(paths(), cfg or {}, model)
