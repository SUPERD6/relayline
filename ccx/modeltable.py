"""Which model really runs where ccx's tables name one: `<hub>/ccx/models.json`, kept apart from the program so that a
new model needs no code change and no new ccx. `ccx models` shows it, `use` changes it, `back` takes the last
change back.

  {"v": 1,
   "use": {"codex": {"gpt-6.1-sol": {"model": "gpt-6.5-sol", "price": {"input": 2.0, "cached": 0.1, "output": 10.0}}}},
   "changes": [{"at": 1766400000, "agent": "codex", "before": {}}]}

`use` reads: where a table says gpt-6.1-sol for Codex, run gpt-6.5-sol. Both tables follow it: [tiers] (`apply`, called by
config.load_config after the person's own files) and the routing rungs (task_routing.load_priors, which reads this file
itself because that script runs without ccx). A model named by a person (`--model`, a role) is run as named. Without the file nothing
changes. This module is the only writer."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

CHANGES_KEEP = 50


def path(p) -> Path:
    return p.state / "models.json"


def read(p) -> dict:
    """The file, {} when there is none; ValueError when it is there and cannot be used."""
    try:
        text = path(p).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        got = json.loads(text)
        if not isinstance(got, dict) or not isinstance(got.get("changes", []), list):
            raise ValueError("not the shape ccx writes")
        for olds in got.get("use", {}).values():
            for new in olds.values():
                if not isinstance(new["model"], str) or not new["model"]:
                    raise ValueError("a replacement without a model name")
    except (ValueError, RecursionError, AttributeError, TypeError, KeyError) as e:
        raise ValueError(f"{path(p)} is damaged ({type(e).__name__}: {e}); fix it, or delete it to go back to the "
                         "models ccx ships") from None
    return got


def in_use(p) -> dict:
    """{agent: {model a table names: {"model": the one that runs, "price"?}}}; {} for a damaged file (`ccx models`
    and `ccx doctor` say so): a run goes on with the tables as they are."""
    try:
        return read(p).get("use") or {}
    except (ValueError, OSError):
        return {}


def apply(cfg: dict, use: dict) -> dict:
    """`cfg` with every model of [tiers] that has been replaced written as the one that runs. A new dict."""
    if not use:
        return cfg
    tiers = {}
    for name, tier in (cfg.get("tiers") or {}).items():
        if isinstance(tier, dict):
            tier = dict(tier)
            for agent, olds in use.items():
                row = tier.get(agent)
                if isinstance(row, dict) and row.get("model") in olds:
                    tier[agent] = {**row, "model": olds[row["model"]]["model"]}
        tiers[name] = tier
    return {**cfg, "tiers": tiers}


def _named(p, cfg: dict) -> dict[str, set]:
    """{agent: the models ccx's tables name for it}, as they stand (replacements included)."""
    from . import learn
    out: dict[str, set] = {}
    for tier in (cfg.get("tiers") or {}).values():
        for agent, row in tier.items() if isinstance(tier, dict) else ():
            if isinstance(row, dict) and isinstance(row.get("model"), str):
                out.setdefault(agent, set()).add(row["model"])
    for r in learn.module(p, "routing").load_priors()["rungs"]:
        if not r.get("replaced_by"):
            out.setdefault(r["agent"], set()).add(r["model"])
    return out


def price(p, agent: str, model: str) -> dict | None:
    """USD per 1M tokens: what the routing priors have for it, else the list models.dev publishes (task-routing keeps a
    copy next to its state, refreshed weekly). None when neither knows the model."""
    from . import learn
    from .agents import vendor
    try:
        tr = learn.module(p, "routing")
        pri = tr.load_priors()
        key = next((r["price"] for r in pri["rungs"] if (r["agent"], r["model"]) == (agent, model)
                    and not r.get("price_assumed")), (pri.get("model_prices") or {}).get(model))
        if key in pri["prices"]:
            return {k: pri["prices"][key][k] for k in ("input", "cached", "output")}
        got = (tr.bench().load(tr.bench_path()).get("prices") or {}).get(f"{vendor(agent)}/{model}") or {}
        return {"input": float(got["input"]), "cached": float(got["cache_read"]), "output": float(got["output"])}
    except Exception:  # noqa: BLE001 — an older skill copy, no list yet, an odd entry: not known
        return None


def _save(p, table: dict) -> None:
    f = path(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(table, indent=1), encoding="utf-8")
        os.replace(tmp, f)
    finally:
        tmp.unlink(missing_ok=True)


def _change(p, edit) -> dict:
    """Read, `edit(table)`, save, under a lock: two sessions changing it at once do not lose one of the two."""
    from . import oslock

    def busy():
        return ValueError("another ccx is changing the model table right now; try again")
    try:
        lock = oslock.take(path(p).with_suffix(".lock"), 5, busy)
    except oslock.Unlockable:
        lock = None                        # a file system without locks: as if there were no second session
    try:
        table = read(p)
        out = edit(table)
        table["v"], table["changes"] = 1, table.get("changes", [])[-CHANGES_KEEP:]
        _save(p, table)
        return out
    finally:
        if lock:
            oslock.let_go(lock)


def use(p, cfg: dict, new: str, old: str, agent: str | None = None, now: float | None = None) -> dict:
    """From now on run `new` where ccx's tables say `old`. -> {"agent", "for", "model", "price"}."""
    from . import allowlist
    new, old = new.strip(), old.strip()
    named = _named(p, cfg)
    agents = [a for a in ([agent] if agent else named) if old in named.get(a, ())]
    if len(agents) != 1:
        have = "; ".join(f"{a}: {', '.join(sorted(named[a]))}" for a in ([agent] if agent in named else sorted(named)))
        raise ValueError(f"{old} is named for {' and '.join(sorted(agents))}: add --agent" if agents else
                         f"no table of ccx names {old!r}{f' for {agent}' if agent else ''}. Named now: {have}")
    agent = agents[0]
    if not new or new == old:
        raise ValueError("name the new model, another one than the old")
    verdict = allowlist.verdict(cfg, agent, new)
    if not verdict["allowed"]:
        raise ValueError(f"{agent}:{new} is not in security.allowed_models, the list of models the person allows. "
                         "Only the person adds one to it; then run this again")

    def edit(table: dict) -> dict:
        olds = table.setdefault("use", {}).setdefault(agent, {})
        table.setdefault("changes", []).append({"at": round(now or time.time()), "agent": agent, "before": dict(olds)})
        entry = {"model": new, **({"price": known} if (known := price(p, agent, new)) else {})}
        # every name that runs `old` now, `old` itself included, runs `new`; `new` runs as itself. So no replacement
        # ever leads to another one
        roots = [k for k, v in olds.items() if v["model"] == old and k != new] + [old]
        olds.update({k: dict(entry) for k in roots})
        olds.pop(new, None)
        return {"agent": agent, "for": roots, "model": new, "price": entry.get("price")}
    return _change(p, edit)


def back(p, agent: str | None = None) -> dict:
    """Take the last change back (of `agent`, or of any). -> {"agent", "runs": {model: model that runs again}}."""
    def edit(table: dict) -> dict:
        changes = table.get("changes") or []
        i = next((i for i in range(len(changes) - 1, -1, -1) if agent in (None, changes[i].get("agent"))), None)
        if i is None:
            raise ValueError(f"nothing to take back{f' for {agent}' if agent else ''}: ccx runs the models it ships")
        last = changes.pop(i)
        who = last["agent"]
        was, before = table.get("use", {}).get(who) or {}, last["before"]
        table.setdefault("use", {})[who] = before
        if not before:
            del table["use"][who]
        return {"agent": who, "runs": {k: before.get(k, {}).get("model", k) for k in {*was, *before}
                                       if before.get(k) != was.get(k)}}
    return _change(p, edit)


def rows(p, cfg: dict) -> list[dict]:
    """One row per tool: {"agent", "tiers": {tier: "model effort"}, "replaced": {old: new}}."""
    uses, out = in_use(p), {}
    for name, tier in (cfg.get("tiers") or {}).items():
        for agent, row in tier.items() if isinstance(tier, dict) else ():
            if isinstance(row, dict) and row.get("model"):
                out.setdefault(agent, {})[name] = " ".join(filter(None, (row["model"], str(row.get("effort") or ""))))
    return [{"agent": a, "tiers": tiers, "replaced": {k: v["model"] for k, v in (uses.get(a) or {}).items()}}
            for a, tiers in out.items()]
