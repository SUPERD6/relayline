"""security.allowed_models (#1059): which models a sub-agent may be started with. Pure functions: nothing here reads or
writes a file or starts a process. Callers: `ccx config set` (the shape of the value), delegate.first_plan (before a
run starts) and delegate.run (before each attempt), plan / capacity / learn (the replacements ccx picks itself).

The key is a list of "agent:model" texts, default [] = no limit. An agent that appears in the list is limited to the
models listed for it; an agent that does not appear is not limited. A model is compared exactly (only leading and
trailing spaces are dropped; case matters; aliases are not expanded). Effort is not part of the list."""
from __future__ import annotations

from .rungs import EFFORT_NAMES


class ModelNotAllowed(ValueError):
    """A run wanted a model that security.allowed_models does not list (raised by callers, not by this module).
    `wanted` is that model (None when the caller did not say); str(e) is the message alone."""

    def __init__(self, message: str = "", wanted: str | None = None):
        super().__init__(message)
        self.wanted = wanted


def parse_entry(entry) -> tuple[str, str]:
    """One "agent:model" text as (agent, model); ValueError says what is wrong with it."""
    if not isinstance(entry, str):
        raise ValueError(f"security.allowed_models: {entry!r} is not a text of the form agent:model")
    # #1223: a model name may hold ':' (`x:free`), so everything after the first colon is the model, except a last part
    # that is an effort name: that is still refused, as before (this list does not limit effort)
    agent, _, model = (x.strip() for x in entry.partition(":"))
    if ":" not in entry:
        raise ValueError(f"security.allowed_models: {entry!r} must be agent:model")
    segments = [x.strip() for x in model.split(":")]
    if len(segments) >= 2 and (segments[-1] in EFFORT_NAMES or not all(segments)):
        raise ValueError(f"security.allowed_models: {entry!r} has three parts; write agent:model "
                         "(this list does not limit effort)")
    if not agent:
        raise ValueError(f"security.allowed_models: {entry!r} has no agent before the colon")
    if not model:
        raise ValueError(f"security.allowed_models: {entry!r} has no model after the colon")
    return agent, model


def parse_list(items) -> list[tuple[str, str]]:
    """Every entry of the list as (agent, model); the first bad entry raises ValueError."""
    if not isinstance(items, (list, tuple)):
        raise ValueError("security.allowed_models must be a list of agent:model texts")
    return [parse_entry(x) for x in items]


def _known_agents(cfg: dict) -> set[str]:
    from .config import DELEGATE_AGENTS
    providers = cfg.get("providers")
    return set(DELEGATE_AGENTS) | (set(providers) if isinstance(providers, dict) else set())


def load(cfg: dict) -> dict[str, frozenset[str]] | None:
    """None = no limit (key missing or empty); else {agent: the models it may use}. A wrong value raises ValueError
    that names the entry, so a hand-edited file is refused instead of being read as "no limit"."""
    sec = cfg.get("security")
    if sec is not None and not isinstance(sec, dict):
        raise ValueError("[security] must be a table")
    raw = sec.get("allowed_models") if sec else None
    if raw is None or (isinstance(raw, (list, tuple)) and not raw):
        return None
    pairs = parse_list(raw)
    known = _known_agents(cfg)
    table: dict[str, set[str]] = {}
    for agent, model in pairs:
        if agent not in known:
            raise ValueError(f"security.allowed_models: {agent!r} is not an agent ccx knows "
                             f"(known: {', '.join(sorted(known))})")
        table.setdefault(agent, set()).add(model)
    return {a: frozenset(m) for a, m in table.items()}


def _judge(table: dict[str, frozenset[str]] | None, agent: str, model: str | None) -> dict:
    if table is None or agent not in table:
        return {"allowed": True}
    wanted = model.strip() if isinstance(model, str) else ""
    listed = sorted(table[agent])
    if wanted in table[agent]:
        return {"allowed": True}
    shown = wanted or "(no model)"
    return {"allowed": False, "agent": agent, "wanted": wanted or None, "allowed_models": listed,
            "why": f"wants {agent}:{shown}, which is not in security.allowed_models ({agent} allows: "
                   f"{', '.join(listed)}); not started. Fix: use --model <a listed model>, or add it to the list."}


def handwritten(cfg: dict, agent: str, sources, find) -> dict:
    """#1081: a model argument written by hand into the arguments ccx appends to the command line is a model ccx did
    not judge. `sources` is [(where, args)], `where` naming the setting ("[permissions].codex.read"); `find` is the
    adapter's `model_args` (None = ccx does not know this CLI's spellings: nothing is judged). Returns {"allowed":
    True}, or the same shape as `verdict` plus "where". No list, or an agent the list does not limit: {"allowed":
    True} without reading a single argument."""
    table = load(cfg)
    if table is None or agent not in table or find is None:
        return {"allowed": True}
    for where, args in sources:
        for model in find(args):
            v = _judge(table, agent, model)
            if v["allowed"]:
                continue
            listed = ", ".join(v["allowed_models"])
            shown = model or "(no model)"
            v["where"] = where
            v["why"] = (f"{where} passes a model argument of its own ({shown}), which is not in "
                        f"security.allowed_models ({agent} allows: {listed}); not started. Fix: take that argument "
                        f"out of {where} (ccx picks the model itself), or use a listed model there, or add it to "
                        "the list.")
            return v
    return {"allowed": True}


def verdict(cfg: dict, agent: str, model: str | None) -> dict:
    """{"allowed": True} or {"allowed": False, "agent", "wanted", "allowed_models", "why"}. The caller adds which
    step wanted it."""
    return _judge(load(cfg), agent, model)


def predicate(cfg: dict):
    """None when nothing is limited (every filter built on this then leaves its input as it is), else a function
    (agent, model) -> bool, the list read once. A wrong value raises ValueError, as `load` does."""
    table = load(cfg)
    if table is None:
        return None
    return lambda agent, model: _judge(table, agent, model)["allowed"]


def limits(cfg: dict) -> dict[str, list[str]]:
    """{agent: the models it may use} for the limited agents; {} when nothing is limited."""
    table = load(cfg)
    return {a: sorted(m) for a, m in sorted((table or {}).items())}
