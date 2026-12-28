"""When and why ccx's alarm started a run (ccx/commands/go_on.py, ccx/standby.py), and the limits kept by both
the alarm and a manual `ccx resume`."""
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


def limits(req) -> dict:
    """For its record: what whoever gave the work held it to (--no-subagents, --subagents N, --budget, --no-escalate,
    --context off), for both manual and unattended resumes."""
    got = {k: v for k, usual in LIMITS.items() if (v := getattr(req, k)) != usual}
    got |= {"share_context": "off"} if req.share_context == "off" else {}
    return {"held_to": got} if got else {}


def keep_limits(req, prev: dict) -> None:
    """Only `ccx resume` (including the alarm's). jobcost.take_over handles --budget and checks raises."""
    if req.resume_overrides is None or not isinstance(held := prev.get("held_to"), dict):
        return
    if "subagents" not in req.resume_overrides:
        if isinstance(spec := held.get("subagents"), str):
            from .subagents import parse_spec
            req.subagents = parse_spec(spec)
        if req.subagents == "off" or held.get("allow_subagents") is False:
            req.allow_subagents = False
    if req.escalate is None and "auto_escalate" not in req.resume_overrides:
        if isinstance(limit := held.get("escalate"), int) and limit >= 0:
            req.escalate = limit
    if req.share_context is None and held.get("share_context") == "off":
        req.share_context = "off"
