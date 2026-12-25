"""New models: those that turned up in a tool's own list (`ccx models --check`, routing.find_models) and no table of ccx
names, and how one put in use does next to the model before it. Nothing here changes which model runs; that is
ccx/modeltable.py, by a person's `ccx models use` and `back`."""
from __future__ import annotations

import time
from pathlib import Path

from . import agents, modeltable                  # `available` and `learn` only where used: every hook loads this
from .small_tasks import enabled

NEW_DAYS = 30          # how long a model that turned up in a tool's own list is shown as one to try
CHECK_EVERY_S = 86400
OLD_DAYS = 90          # how far back the replaced model's work is read
LOOK_EVERY = 10        # judged pieces of the new model between two looks: a look at each one would warn by chance too often
OLD_MIN = 20
CHANCE = 0.05          # warn when equally good models would differ this much less often than this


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
    import os
    import subprocess
    from .config import ccx_argv
    from .winproc import BACKGROUND as flags
    stamp.parent.mkdir(parents=True, exist_ok=True)
    _touch(stamp)                                   # before it runs: one that fails is not started again at every session
    subprocess.Popen([*ccx_argv(), "models", "--check"], env={**os.environ, "CCX_UNHEARD": "1"},
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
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


def _since(table: dict, agent: str, old: str) -> tuple[dict, str] | None:
    """The change that put the model in use that runs for `old` now, and the model that ran before it."""
    after = table["use"].get(agent) or {}
    for c in reversed(table["changes"]):
        if c["agent"] == agent:
            if c["before"].get(old, old) != after.get(old, old):
                return c, c["before"].get(old, old)
            after = c["before"]
    return None                            # older than CHANGES_KEEP changes


def _chance(bad: int, groups) -> float:
    """How often `bad` or more pieces of the new model would be the wrong ones if both were equally good within each
    group of like work (Fisher's test, group by group).
    `groups`: (pieces of the new one, of the old one, wrong of both)."""
    from math import comb
    odds = [1.0]                           # odds[x]: the chance that x of the new model's pieces are wrong
    for n, old_n, wrong in groups:
        here = [comb(n, x) * comb(old_n, wrong - x) / comb(n + old_n, wrong) if x <= wrong else 0 for x in range(n + 1)]
        both = [0.0] * (len(odds) + n)
        for x, a in enumerate(odds):
            for y, b in enumerate(here):
                both[x + y] += a * b
        odds = both
    return sum(odds[bad:])


def compare(p, table: dict, agent: str, old: str, now: float | None = None) -> dict | None:
    """How the model that runs for `old` has done since it was put in use, next to the one before it: judged pieces of
    real work not right the first time, like with like (kind of work and effort). {"new", "before", "judged": pieces of
    the new one so far, "n" and "bad": of them at the last look (every LOOK_EVERY pieces), "old_n" and "old_bad": the
    old one's, "expected": how many of the `n` would be wrong if both were equally good, "unjudged": how many were left
    out because nobody judged them in time, "worse"}; "worse" None: too few to say."""
    from . import ways
    from .verdicts import SOFT_AFTER_H
    if not (found := _since(table, agent, old)):
        return None
    change, before = found
    now, new, at = now or time.time(), table["use"][agent][old], change.get("at") or 0
    theirs, mine, unjudged = {}, [], 0
    for ts, x in sorted(((_number(x.get("ts")), x) for x in ways.pieces(p, days=(now - at) / 86400 + OLD_DAYS)),
                        key=lambda pair: pair[0]):
        who, model, effort = x.get("began") or (None, None, None)
        group = (str(x["kind"]), str(effort))
        wrong = x["judged"] and (not x["first_right"] or x["opening_failed"] or x["attempt_failed"])
        if who != agent:
            continue
        if model == before and x["judged"] and at - OLD_DAYS * 86400 <= ts < at:
            theirs.setdefault(group, []).append(wrong)
        elif model == new and ts >= at and group in theirs:
            if x["judged"]:
                mine.append((group, wrong))
            elif now - ts < SOFT_AFTER_H * 3600:
                break                      # wrong work is judged at once, good work often by itself after SOFT_AFTER_H
            else:
                unjudged += 1
    look = mine[:len(mine) // LOOK_EVERY * LOOK_EVERY]
    groups = {g: ([w for k, w in look if k == g], theirs[g]) for g in {g for g, _ in look}}
    out = {"new": new, "before": before, "judged": len(mine), "n": len(look), "bad": sum(w for _, w in look),
           "old_n": sum(len(o) for _, o in groups.values()),
           "old_bad": sum(sum(o) for _, o in groups.values()),
           "expected": round(sum(len(n) * (sum(n) + sum(o)) / (len(n) + len(o)) for n, o in groups.values()), 1),
           "unjudged": unjudged, "worse": None}
    if look and out["old_n"] >= OLD_MIN:
        out["worse"] = _chance(out["bad"], [(len(n), len(o), sum(n) + sum(o)) for n, o in groups.values()]) <= CHANCE
    return out


def _number(x) -> float:
    return x if isinstance(x, (int, float)) else 0


def undo(table: dict, agent: str, old: str) -> str:
    """How to make the model before it run for `old` again. `back` takes the tool's last change back, so later changes go
    with it; `use BEFORE --for NEW` is no way around that, it moves every other name NEW runs for too."""
    if not (found := _since(table, agent, old)):
        return "too many changes since to take it back"
    mine = [c for c in table["changes"] if c["agent"] == agent]
    later = len(mine) - 1 - next(i for i, c in enumerate(mine) if c is found[0])
    return f"ccx models back --agent {agent}" + (
        f", {later + 1} times: takes back {later} later change{'s' * (later > 1)} of {agent} too" if later else "")


def said(got: dict, go_back: str) -> str:
    """A look (`compare`) in words."""
    if got["worse"] is None:
        return (f"after {got['n']} judged pieces it could not be compared: {got['before']} was judged on {got['old_n']} "
                f"pieces of such work, {OLD_MIN} are needed")
    counts = (f"ot right the first time: {got['bad']} of {got['n']} pieces, {got['before']} before it "
              f"{got['old_bad']} of {got['old_n']}; of two equally good models it would be about {got['expected']:g} of "
              f"those {got['n']}")
    return f"looks worse than {got['before']}. N{counts}. Go back: {go_back}" if got["worse"] else "n" + counts


def after_verdict(p, record: dict) -> str | None:
    """A verdict just came in. When it makes LOOK_EVERY more judged pieces of a model put in use, the model is compared
    with the one before it, once: the look is kept in that change (`ccx models` shows it), and a verdict that comes late
    or changes waits for the next one. -> the line to show when it looks worse, and by more than was said before."""
    ran = {(a.get("agent") or record.get("provider") or record.get("to"), a.get("model"))
           for a in record.get("attempts") or () if isinstance(a, dict)}
    for agent, old in [(a, old) for a, olds in modeltable.in_use(p).items() for old, new in olds.items() if (a, new) in ran]:
        table = modeltable.read(p)
        if not (got := compare(p, table, agent, old)) or got["n"] <= _looked(table, agent, old):
            continue
        if got["unjudged"]:                # good work a session start would have judged by now
            from .verdicts import soft_verdicts
            soft_verdicts(p)
            got = compare(p, table, agent, old)

        def edit(table: dict, agent=agent, old=old, got=got) -> bool:
            if table["use"].get(agent, {}).get(old) != got["new"] or got["n"] <= _looked(table, agent, old):
                return False
            change, share = _since(table, agent, old)[0], got["bad"] / got["n"]
            change["look"] = got
            if tell := bool(got["worse"]) and share > change.get("told", 0):
                change["told"] = share
            return tell or None
        if modeltable._change(p, edit):
            return f"{got['new']} {said(got, undo(modeltable.read(p), agent, old))}"
    return None


def _looked(table: dict, agent: str, old: str) -> int:
    """How many pieces the last look at the model that runs for `old` was made of."""
    return ((_since(table, agent, old) or ({}, ""))[0].get("look") or {}).get("n", 0)


def rows(p, cfg: dict) -> list[dict]:
    """The rows of modeltable.rows, each with "compared": {old: the last look, see `after_verdict`}, "undo": {old:
    command} and "not_used" (see above); and one for a tool without tiers that has a list."""
    got = modeltable.rows(p, cfg)
    can_say = [a for a in agents.NAMES if agents.get(a).ask_models]
    have = {r["agent"] for r in got}
    got += [{"agent": a, "tiers": {}, "replaced": {}} for a in can_say if a not in have and not_used(p, cfg, a)]
    table = modeltable.read(p)
    return [{**r, "compared": {old: found[0]["look"] for old in r["replaced"]
                               if (found := _since(table, r["agent"], old)) and found[0].get("look")},
             "undo": {old: undo(table, r["agent"], old) for old in r["replaced"]},
             "not_used": not_used(p, cfg, r["agent"]) if r["agent"] in can_say else None} for r in got]
