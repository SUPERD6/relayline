"""When and why ccx's alarm started a run (ccx/commands/go_on.py, ccx/standby.py), and the limits that every
run keeps which goes on with a job (delegate.hold_limits)."""
from __future__ import annotations

import json
import os

WENT_ON = "CCX_WENT_ON"         # set for the `ccx resume` that go_on.py starts: {"at", "why", "n"} (`came`)


def came() -> dict:
    """For the record of a run that the alarm started: when, why, and how often that has happened to its job. Taken out of
    the environment: a fix round inside this run, and whatever it starts, was not."""
    try:
        got = json.loads(os.environ.pop(WENT_ON, None) or "null")
    except ValueError:
        got = None
    return {"went_on": got} if isinstance(got, dict) else {}


LIMITS = {"allow_subagents": True, "subagents": "auto", "budget_usd": None, "escalate": None}


# the option a person names -> the fields of `held_to` it decides. --budget is a cap: jobcost.take_over
NAMED = {"subagents": ("allow_subagents", "subagents"), "escalate": ("escalate",), "share_context": ("share_context",)}


def limits(req) -> dict:
    """For its record: what the job is held to (--no-subagents, --subagents N, --budget, --no-escalate, --context off), and
    which of these were named on a `ccx resume`, or with --context on: a limit that was lifted leaves nothing else behind.
    `limits_kept`: which were only taken over from the job before (keep_limits)."""
    got = {k: v for k, usual in LIMITS.items() if (v := getattr(req, k)) != usual}
    got |= {"share_context": "off"} if req.share_context == "off" else {}
    named = [*(req.resume_overrides or ())]
    if req.share_context not in (None, "off") and "share_context" not in named:
        named.append("share_context")
    kept = [name for name in req.limits_kept if got.keys() & {*NAMED[name]}]
    return {**({"held_to": got} if got else {}), **({"limits_named": named} if named or req.resume_overrides is not None else {}),
            **({"limits_kept": kept} if kept else {})}


def _how_many(held: dict) -> float:
    """How many sub-agents this leaves room for, to compare two of them: none for a ban, no end where nothing was said."""
    spec = held.get("subagents")
    if held.get("allow_subagents") is False or spec == "off":
        return 0
    return int(spec) if isinstance(spec, str) and spec.isdecimal() else float("inf")


def last_named(p, prev: dict) -> dict:
    """What the job of `prev` is held to: of each limit what was said last, whichever of its runs is named now."""
    from . import jobcost
    try:
        found = sorted((r for r in jobcost.runs(p, prev)[0].values() if r), key=jobcost.when)
    except Exception:  # noqa: BLE001 — jobcost.take_over meets it again, and says so
        found = [prev]
    out: dict = {}
    for rec in found:
        held = rec.get("held_to") if isinstance(rec.get("held_to"), dict) else {}
        named, kept = (rec.get(k) if isinstance(rec.get(k), list) else () for k in ("limits_named", "limits_kept"))
        for name, fields in NAMED.items():
            if name not in named and out.get("escalate") is False and type(held.get(name)) is int:
                continue                    # ccx's own number (below) lifts no --no-escalate
            if name == "subagents" and name in kept and _how_many(held) > _how_many(out):
                continue                    # only taken over there, maybe while the record of a ban could not be read: it lifts none
            if name in named or held.keys() & {*fields}:
                out = {k: v for k, v in out.items() if k not in fields} | {k: held[k] for k in fields if k in held}
    return out


def keep_limits(p, req, prev: dict) -> None:
    """For a run that goes on with the job of `prev`: what was said of it before and is not named now."""
    if req.review_round:                    # made from the request it belongs to
        req.limits_kept = tuple(NAMED)
        return
    held, named, kept = last_named(p, prev), req.resume_overrides or (), []
    if "subagents" not in named and req.subagents == "auto":
        if isinstance(spec := held.get("subagents"), str):
            from .subagents import parse_spec
            req.subagents = parse_spec(spec)
            kept.append("subagents")
        if req.subagents == "off" or held.get("allow_subagents") is False:
            req.allow_subagents = False
            kept.append("subagents")
    if "escalate" not in named:
        # a number is ccx's own (the starts the queue has left; 0: `ccx ask`, an answer on the board), no word of a person:
        # only the alarm goes by it
        left = held.get("escalate")
        if left is False or req.escalate is None and type(left) is int and left >= 0 and os.environ.get(WENT_ON):
            kept += ["escalate"] if req.escalate is None else []
            req.escalate = left
    if req.share_context is None and held.get("share_context") == "off":
        req.share_context = "off"
        kept.append("share_context")
    req.limits_kept = tuple(dict.fromkeys(kept))
