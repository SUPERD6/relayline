"""Counting what a run used: the attempts of its record, numbers fit to add up, tokens, and what the [billing] settings
make of them. Nothing here reads or writes a file (moved from ledger.py and leadcost.py, #1589)."""
from __future__ import annotations

import math


def attempts_of(record) -> list[dict]:
    """#1140: a run's attempts that can be read. run.json's `attempts` is a list of objects; another shape (a number,
    a string, an object: hand-edited or damaged) counts as no attempts, and an item that is not an object as no
    attempt, so reading the record (`ccx show`, the ledger row, the sweep) does not raise on it. The record is not
    changed; the items themselves are not checked."""
    atts = record.get("attempts") if isinstance(record, dict) else None
    return [a for a in atts if isinstance(a, dict)] if isinstance(atts, list) else []


def _is_num(x) -> bool:
    """A number. A bool is not one (`True` is an int to Python, but nobody means 1 by it in a record). The one place
    that says so: the other checks here and in `report` build on it (#1158)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_finite_num(x) -> bool:
    """A real number: not `inf` / `NaN`, not an integer too large for a float (`math.isfinite` raises OverflowError
    on it) (#1151)."""
    if not _is_num(x):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def _bad_num(x) -> bool:
    """A number that is not a real one (`inf`, `NaN`, an integer no float can hold): what a damaged record or ledger
    line can carry. A string, None or a bool is not this: it is as wrong or as fine as it was before (#1158)."""
    return _is_num(x) and not _is_finite_num(x)


def _ok_num(x, default=0):
    """`x`, or `default` when it is a bad number: such a value is "not known", not a figure to add up or show (#1158)."""
    return default if _bad_num(x) else x


def _count(v) -> int:
    """A token count as an int. A bad number (`inf` / `NaN`, which `int()` raises on; an integer too large for a
    float, which raises when it is weighted) is not a count and is taken as 0 (#1151, #1158); anything else is
    converted as before."""
    if _bad_num(v):
        return 0
    return int(v or 0)


def _token_total(u: dict) -> int:
    """Normalized buckets only: the 1-hour cache-write subset must not be counted twice."""
    if any(k in u for k in ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens")):
        return sum(_count(u.get(k)) for k in
                   ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens"))
    # Old compact usage: input already includes cache_write.
    return sum(_count(u.get(k)) for k in ("input", "cached", "output"))


def est_tokens(text: str) -> float:
    """Rough tokens: ~4 ASCII characters per token, ~1 token per other character (CJK)."""
    a = sum(1 for c in text if ord(c) < 128)
    return a / 4 + (len(text) - a)


def billing_config(cfg: dict) -> dict:
    """Validate billing settings where they are consumed, including hand-edited TOML."""
    b = cfg.get("billing", {})
    if not isinstance(b, dict):
        raise ValueError("billing must be a table")
    if b.get("mode", "api") not in ("api", "subscription"):
        raise ValueError("billing.mode must be api or subscription")

    def weight(v, key):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{key} must be a finite non-negative number (units per token)")

    weight(b.get("quota_unit", 1.0), "billing.quota_unit")
    for group in ("vendors", "providers"):
        entries = b.get(group, {})
        if not isinstance(entries, dict):
            raise ValueError(f"billing.{group} must be a table")
        for name, entry in entries.items():
            key = f"billing.{group}.{name}"
            if not isinstance(entry, dict):
                raise ValueError(f"{key} must be a table")
            if "quota_unit" in entry:
                weight(entry["quota_unit"], f"{key}.quota_unit")
            models = entry.get("models", {})
            if not isinstance(models, dict):
                raise ValueError(f"{key}.models must be a table of model weights")
            for model, value in models.items():
                weight(value, f"{key}.models.{model}")
    return {"mode": b.get("mode", "api"), "quota_unit": b.get("quota_unit", 1.0),
            "vendors": b.get("vendors", {}), "providers": b.get("providers", {})}


def quota_units(cfg: dict, agent: str, model: str, u: dict) -> float:
    """A configured token proxy, not the vendor's remaining quota or an invoice."""
    from .agents import vendor
    b = billing_config(cfg)
    unit = b["quota_unit"]
    for entry in (b["vendors"].get(vendor(agent, cfg), {}), b["providers"].get(agent, {})):
        unit = entry.get("models", {}).get(model, entry.get("quota_unit", unit))
    return round(_token_total(u) * unit, 6)
