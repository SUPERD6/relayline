"""Which models run in place of the ones ccx's tables name, as `ccx models use` wrote it (ccx/modeltable.py changes it;
`load_config` applies it)."""
from __future__ import annotations

import json
from pathlib import Path


def path(p) -> Path:
    return p.state / "models.json"


def read(p) -> dict:
    """The file, {} when there is none; ValueError when it is there and any of it cannot be used (task_routing's
    `replacements` has the same rule, so both tables follow it or neither does)."""
    try:
        text = path(p).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        got = json.loads(text)
        maps = [*got["use"].values(), *got["seen"].values(), *(c["before"] for c in got["changes"])]
        if not all(isinstance(m, str) and m for m in [*(c["agent"] for c in got["changes"]),
                                                      *(m for olds in maps for m in olds.values())]):
            raise ValueError("a replacement without a model name")
    except (ValueError, RecursionError, AttributeError, TypeError, KeyError) as e:
        raise ValueError(f"{path(p)} is damaged ({type(e).__name__}: {e}); fix it, or delete it to go back to the "
                         "models ccx ships") from None
    return got


def apply(cfg: dict, use: dict) -> dict:
    """`cfg` with every replaced model in [tiers], [review] by and also, and [providers.*] models written as the
    one that runs. A new dict."""
    if not use:
        return cfg

    def runs(agent, model):
        return use.get(agent, {}).get(model, model) if isinstance(model, str) else model

    def rung(text):
        agent, _, rest = str(text).partition(":")
        model, sep, effort = rest.rpartition(":")
        return f"{agent}:{runs(agent, model)}:{effort}" if sep else text

    def tier(rows):
        return {a: {**r, "model": runs(a, r["model"])} if isinstance(r, dict) and "model" in r else r
                for a, r in rows.items()} if isinstance(rows, dict) else rows
    out = {**cfg, "tiers": {name: tier(rows) for name, rows in (cfg.get("tiers") or {}).items()}}
    review = out["review"] = dict(cfg.get("review") or {})
    if isinstance(review.get("also"), list):
        review["also"] = [rung(r) for r in review["also"]]
    if isinstance(review.get("by"), dict):
        review["by"] = {writer: rung(r) for writer, r in review["by"].items()}
    if cfg.get("providers"):
        out["providers"] = {a: {**v, "models": [runs(a, m) for m in v["models"]]}
                            if isinstance(v, dict) and isinstance(v.get("models"), list) else v
                            for a, v in cfg["providers"].items()}
    return out
