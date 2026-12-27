"""What a run takes along that ccx's alarm started with nobody there (ccx/commands/go_on.py, ccx/standby.py): when and why, and
what whoever gave the work held it to."""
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
    --context off), as `ccx resume` cannot be told all of these."""
    got = {k: v for k, usual in LIMITS.items() if (v := getattr(req, k)) != usual}
    got |= {"share_context": "off"} if req.share_context == "off" else {}
    if req.required_session:
        got["required_session"] = True  # its queue owns recovery, even after a power cut
    return {"held_to": got} if got else {}


def keep_limits(req, prev: dict) -> None:
    """Nobody is there to say them again when ccx goes on by itself."""
    if os.environ.get(WENT_ON) and isinstance(held := prev.get("held_to"), dict):
        for k in held.keys() & {*LIMITS, "share_context"}:
            setattr(req, k, held[k])
