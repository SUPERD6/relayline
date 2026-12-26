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


def of_reviews(rec: dict, key: str):
    """`key` (usd, usd_unknown, used_unknown) of a run's review and of those it dropped because a check failed, together."""
    return sum((rec.get(k) or {}).get(key) or 0 for k in ("review", "review_dropped"))


def own_usd(rec: dict) -> float:
    """What this one run cost: its attempts and its reviews (not a review's fix round, which is another run)."""
    return sum(a.get("ae_usd") or 0 for a in attempts_of(rec)) + of_reviews(rec, "usd")


def _is_num(x) -> bool:
    """A number. A bool is not one (`True` is an int to Python, but nobody means 1 by it in a record). The one place
    that says so: the other checks here and in `report` build on it (#1158)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def is_finite_num(x) -> bool:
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
    return _is_num(x) and not is_finite_num(x)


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


def _no_price(ae) -> bool:
    """`ae_usd` gives no price: None, or a bad number (`inf`, `NaN`, too large for a float), which #1158 reads as "not
    known" as well (#1240)."""
    return ae is None or _bad_num(ae)


def used_tokens_unpriced(attempt: dict) -> bool:
    """#1060: an attempt that used tokens (some usage number above 0) but has no API-equivalent price (`ae_usd` None).
    One that never started, or reported no usage or only zeros, is not one: there was nothing to price."""
    use = attempt.get("usage") or {}
    return _no_price(attempt.get("ae_usd")) and any(
        isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in use.values())


# #1124: attempt `kind`s meant for "the service turned the request away, so no model work was done and the cost is
# 0" (the lead session's call). Read from the code: `cliparts.classify` looks for keywords in the CLI's own error
# text (it does not look at a status code): "quota" (rate or usage limit, 429, exhausted credits) and "auth"
# (unauthorized, not logged in, api key), and the Claude parser sets "quota" on a rejected rate-limit event. Not in
# it, so counted unknown when the attempt ran and has no usage (not sure that nothing was done): "model" (also a
# keyword match, and a first match over the others), "capacity" (an overloaded model can answer after some work),
# "error", "timeout", "over_budget", "user_stopped", "killed", "interrupted" (a run was cut), "ok", "split",
# "needs_write", "env" (a result came back). Gaps: for each kind in it, a refusal that came after the CLI had worked
# for a while (over ACP one after a tool call is marked `usage_partial`), whose usage was not read back, looks the same as one on the spot and is not counted unknown; and a
# kind judged wrong from the keywords counts a run that ran with no usage as known (#1153).
REFUSED_ON_THE_SPOT = ("quota", "auth")


def cost_unknown(attempt: object) -> bool:
    """#1124: the one rule for "this attempt's cost is unknown", for a record read off disk (`ccx way`'s
    `missing_cost_n`, the queue's mark, the `--max-usd` receipt). `ae_usd` is None (the price could not be worked out)
    and either (a) usage has a number above 0 (`used_tokens_unpriced`), or (b) the attempt ran (`started_at`, written
    only when the CLI was launched, or `recovered`, which ccx writes on an attempt of a run that died and on a timed
    out, over-budget or stopped one whose partial usage it read back) and its `kind` is not one the
    service refused on the spot (`REFUSED_ON_THE_SPOT`): it may have cost something we could not read back. An attempt
    that never started (no `started_at`; a launch that failed, or a `ccx stop` before launch) is not unknown: there was
    nothing to price. A ledger row (the queue reads rows too) has no `started_at`: its `startup_seconds` key, written
    only when some attempt of the run started, stands for it, and its `kind` is the run's last one (a row of a run
    that died has neither, so it is judged by its usage only). An item that is not an object is not an attempt. A
    `usage` that is present but not an object cannot be read, so it counts as unknown (`ae_usd` None); a missing or
    None one is read as empty usage. An attempt marked `usage_partial` (#1240: stopped with no transcript to read, its
    usage and `ae_usd` only what its stream surely showed) is unknown too: its `ae_usd` is a floor, which the caps count."""
    if isinstance(attempt, dict) and attempt.get("usage_partial"):
        return True                     # #1240: its ae_usd is only the known lower bound (what the stream surely showed)
    if not isinstance(attempt, dict) or not _no_price(attempt.get("ae_usd")):
        return False
    use = attempt.get("usage")
    if use is not None and not isinstance(use, dict):
        return True
    if used_tokens_unpriced(attempt):
        return True
    ran = bool(attempt.get("started_at")) or "startup_seconds" in attempt or bool(attempt.get("recovered"))
    return ran and attempt.get("kind") not in REFUSED_ON_THE_SPOT


def missing_usage(usage: dict) -> str:
    """#1564: what an attempt that answered did not say of its tokens: "all", "part" or "" (nothing is missing). An
    answer is never made of 0 tokens, nor without reading or without writing any, so a 0 there is a number the CLI
    gave under a name ccx does not know (a new release), not a count. Only for an attempt that came back with a
    result: one refused at once did use nothing."""
    if not isinstance(usage, dict):
        return "all"
    wrote = _count(usage.get("output_tokens")) > 0
    took = any(_count(v) > 0 for k, v in usage.items() if k != "output_tokens")
    return "" if wrote and took else "part" if wrote or took else "all"


def as_said(outcome, partial: bool) -> tuple[dict, bool]:
    """(what an attempt used as far as it is known, {} for nothing known; whether a part of it is missing)."""
    usage = outcome.usage
    gap = missing_usage(usage) if outcome.ok and usage else ""       # #1564: it answered, so a 0 is no count
    if outcome.usage_short and gap != "all":
        gap = "part" if any(usage.values()) else "all"
    if gap == "all":        # one that ran out of quota or its login on the way did something: not the $0 of one refused at once
        return {}, partial or outcome.usage_short and outcome.kind in REFUSED_ON_THE_SPOT
    return usage, partial or bool(gap)


def cost_words(usd: float, unknown, about: str = "") -> str:
    """A cost for a person: "$0.0026", "$0.0026 + unknown" when a part of it is not known (`unknown`: how many, or
    whether), "unknown" when none of it is: never $0.0000 for that (#1564)."""
    if unknown and not usd:
        return "unknown"
    return f"{about}${usd:.4f}" + (" + unknown" if unknown else "")


def usage_unread(attempt: object) -> bool:
    """#1564: whether the tokens this attempt used are not (all) known: it ran and no usage could be read back, or only
    a part (`usage_partial`). Its numbers are then missing, not 0. Not the same as `cost_unknown`, which is also true of
    an attempt whose tokens are known and whose model has no price. A ledger row may be asked too (row_usage_unread)."""
    if not cost_unknown(attempt):
        return False
    if attempt.get("usage_partial") or not isinstance(attempt.get("usage") or {}, dict):
        return True
    return not used_tokens_unpriced(attempt)


def amount(v) -> float:
    """A number read off disk, 0 for anything else."""
    return float(v) if is_finite_num(v) else 0.0


def day_part(record) -> dict:
    """The part of the day's money a run took (ccx/daymoney.py): `usd` for the agents `with`, `base`: what its attempts had
    cost before, `n`: how many there were, `held` while an attempt works, `till`: when that ended, `lost`: see day_lost,
    `module`: the one at work, when it is a module, and `unknown_usd`: what it counts as when it does not say what it used."""
    part = record.get("day_part") if isinstance(record, dict) else None
    ok = isinstance(part, dict) and isinstance(part.get("with"), list) and all(isinstance(x, str) for x in part["with"])
    return part if ok else {}


def day_known(record: dict, names) -> float:
    return sum(amount(a.get("ae_usd")) for a in attempts_of(record) if a.get("agent") in names)


def day_rest(record: dict) -> float:
    """What of its part a run has not used, as far as costs are known."""
    part = day_part(record)
    return max(0.0, amount(part.get("usd")) + amount(part.get("base")) - day_known(record, part["with"])) if part else 0.0


def _silent(attempt: dict) -> bool:
    """A module's attempt that got its task and came back without usage: also when it says that its quota is used up."""
    return bool(attempt.get("started_at")) and not attempt.get("usage")


def day_lost(record: dict, at_work: bool = False) -> list[dict]:
    """What of a run's parts counts as spent though no attempt says so, each for the account it was of ({"with", "usd"}): all
    that was left of one when an attempt ended whose cost is unknown, or when the run was closed with its agent still `at_work`.
    A module's (`module`) is what the settings said then; daymoney._unsaid asks them again."""
    part, atts = day_part(record), attempts_of(record)
    module = part.get("module")
    lost = part["lost"] if isinstance(part.get("lost"), list) else []
    if part.get("held") and (at_work or len(atts) > amount(part.get("n")) and (cost_unknown(atts[-1]) or module and _silent(atts[-1]))
                             and atts[-1].get("agent") in part["with"]) and (rest := day_rest(record)):
        its = {"usd": amount(part.get("unknown_usd")), "module": module} if module else {"usd": round(rest, 6)}
        return [*lost, {"with": part["with"], **its}]
    return lost


def day_settle(record: dict, at: float, at_work: bool = False) -> None:
    """An attempt ended: what it did not use of the part is free again. `over`: nothing of this part can be used any more."""
    part = day_part(record)
    if part.get("held"):
        lost = day_lost(record, at_work)
        part.update(held=False, till=at, **({"lost": lost, "over": True} if lost and lost is not part.get("lost") else {}))
