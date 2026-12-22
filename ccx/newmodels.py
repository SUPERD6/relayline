"""New models: those that turned up in a tool's own list (`ccx models --check`, routing.find_models) and no table of ccx
names. Nothing here puts one in use; that is ccx/modeltable.py, by a person's `ccx models use`."""
from __future__ import annotations

import time
from pathlib import Path

from . import agents, modeltable                  # `available` and `learn` only where used: every hook loads this
from .small_tasks import enabled

NEW_DAYS = 30          # how long a model that turned up in a tool's own list is shown as one to try
CHECK_EVERY_S = 86400


def not_used(p, cfg: dict, agent: str, now: float | None = None) -> dict | None:
    """What the tool's own list has and no table of ccx names (nor was ever put in use): {"new": {model: when it turned
    up}, "other": [the ones that were there from the first look, or came more than NEW_DAYS ago]}. None: never asked."""
    from . import available, learn
    offered = available.offered(p, agent)
    if offered is None:
        return None
    table, now, review = modeltable.read(p), now or time.time(), cfg.get("review") or {}
    named = [str(r).partition(":") for r in [*(review.get("by") or {}).values(), *(review.get("also") or [])]]
    known = {*modeltable._named(p, cfg).get(agent, ()), *table.get("seen", {}).get(agent, ()),
             *modeltable.in_use(p).get(agent, ()),
             *(rest.rpartition(":")[0] for who, _, rest in named if who == agent),
             *(r["model"] for r in learn.module(p, "routing").load_priors()["rungs"] if r["agent"] == agent)}
    left = {m: at for m, at in offered.items() if m not in known}
    new = {m: at for m, at in left.items() if at and now - at < NEW_DAYS * 86400}
    return {"new": new, "other": [m for m in left if m not in new]}


def check_later(p, cfg: dict) -> bool:
    """routing.find_models (off as shipped): at session start, once a day, `ccx models --check` in a process of its own;
    the session does not wait for it. Returns whether one was started."""
    stamp = p.state / "models-check.stamp"
    if not enabled(cfg, "find_models") or _touched(stamp) > time.time() - CHECK_EVERY_S:
        return False
    import subprocess
    from .config import ccx_argv
    from .winproc import BACKGROUND as flags
    stamp.parent.mkdir(parents=True, exist_ok=True)
    _touch(stamp)                                   # before it runs: one that fails is not started again at every session
    subprocess.Popen([*ccx_argv(), "models", "--check"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, cwd=str(p.state), **flags)
    return True


def to_tell(p, cfg: dict) -> list[str]:
    """["codex gpt-7-sol", ...]: the new models no session was told of (`told`) yet; none with routing.find_models off."""
    if not enabled(cfg, "find_models"):
        return []
    since, out = _touched(p.state / "models-told.stamp"), []
    for agent in agents.NAMES:
        new = (not_used(p, cfg, agent) or {}).get("new") or {} if agents.get(agent).ask_models else {}
        out += [f"{agent} {m}" for m, at in new.items() if at > since]
    return out


def told(p) -> None:
    _touch(p.state / "models-told.stamp")


def _touch(stamp: Path) -> None:
    stamp.write_text(str(int(time.time())), encoding="utf-8")


def _touched(stamp: Path) -> float:
    """When the stamp was last written; 0 without one, or with a date in the future (a clock set back)."""
    try:
        at = stamp.stat().st_mtime
    except OSError:
        return 0
    return at if at < time.time() + 60 else 0


def rows(p, cfg: dict) -> list[dict]:
    """The rows of modeltable.rows, each with "not_used" (see above); and one for a tool without tiers that has a list."""
    got = modeltable.rows(p, cfg)
    can_say = [a for a in agents.NAMES if agents.get(a).ask_models]
    have = {r["agent"] for r in got}
    got += [{"agent": a, "tiers": {}, "replaced": {}} for a in can_say if a not in have and not_used(p, cfg, a)]
    return [{**r, "not_used": not_used(p, cfg, r["agent"]) if r["agent"] in can_say else None} for r in got]
