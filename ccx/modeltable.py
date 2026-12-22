"""Which model really runs where ccx's tables name one: `<hub>/ccx/models.json`, kept apart from the program so that a
new model needs no code change and no new ccx. `ccx models` shows it, `use` changes it, `back` takes the last
change back.

  {"v": 1,
   "use": {"codex": {"gpt-6.1-sol": "gpt-6.5-sol"}},
   "seen": {"codex": {"gpt-6.5-sol": "gpt-6.1-sol"}},
   "changes": [{"at": 1766400000, "agent": "codex", "before": {}, "told": 0.5}]}

`use` reads: where a table says gpt-6.1-sol for Codex, run gpt-6.5-sol. `seen` keeps every model ever put in use, with
the name in ccx's tables it ran for: `back` leaves it, so that what its runs cost can still be worked out. The tables that start a model follow it: [tiers],
[review] also and the providers' models (`apply`, called by config.load_config after the person's own files), and the
routing rungs (task_routing.load_priors, which reads this file itself because that script runs without ccx). A model
named by a person (`--model`, a role) is run as named. Without the file nothing changes. This module is the only
writer."""
from __future__ import annotations

import json
import time
from pathlib import Path

CHANGES_KEEP = 50
NEW_DAYS = 30          # how long a model that turned up in a tool's own list is shown as one to try
CHECK_EVERY_S = 86400
OLD_DAYS = 90          # how far back the replaced model's work is read
LOOK_EVERY = 10        # judged pieces of the new model between two looks: a look at each one would warn by chance too often
OLD_MIN = 20
CHANCE = 0.05          # warn when equally good models would differ this much less often than this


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


def in_use(p) -> dict:
    """{agent: {model a table names: the one that runs}}; {} for a damaged file (`ccx models` and `ccx doctor` say
    so): a run goes on with the tables as they are."""
    try:
        return read(p).get("use") or {}
    except (ValueError, OSError):
        return {}


def apply(cfg: dict, use: dict) -> dict:
    """`cfg` with every replaced model in [tiers], [review] also and [providers.*] models written as the one that
    runs. A new dict."""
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
    if isinstance((cfg.get("review") or {}).get("also"), list):
        out["review"] = {**cfg["review"], "also": [rung(r) for r in cfg["review"]["also"]]}
    if cfg.get("providers"):
        out["providers"] = {a: {**v, "models": [runs(a, m) for m in v["models"]]}
                            if isinstance(v, dict) and isinstance(v.get("models"), list) else v
                            for a, v in cfg["providers"].items()}
    return out


def _named(p, cfg: dict) -> dict[str, set]:
    """{agent: the models ccx's tables name for it}, as they stand (replacements included)."""
    from . import learn
    out: dict[str, set] = {}
    for tier in (cfg.get("tiers") or {}).values():
        for agent, row in tier.items() if isinstance(tier, dict) else ():
            if isinstance(row, dict) and isinstance(row.get("model"), str):
                out.setdefault(agent, set()).add(row["model"])
    for agent, v in (cfg.get("providers") or {}).items():
        out.setdefault(agent, set()).update(m for m in v.get("models") or () if isinstance(m, str))
    for r in learn.module(p, "routing").load_priors()["rungs"]:
        if not r.get("replaced_by"):
            out.setdefault(r["agent"], set()).add(r["model"])
    return {a: models for a, models in out.items() if models}


def not_followed(p, uses: dict) -> list[str]:
    """"agent old" of each replacement the routing table does not follow: a skill copy older than `ccx models`, or a
    TASK_ROUTING_HOME of its own. A pick by difficulty then still names the old model."""
    from . import learn
    tr = learn.module(p, "routing")
    if not hasattr(tr, "with_replacements"):
        return sorted(f"{a} {old}" for a, olds in uses.items() for old in olds)
    return sorted({f"{r['agent']} {r['model']}" for r in tr.load_priors()["rungs"]
                   if r["model"] in uses.get(r["agent"], {}) and not r.get("replaced_by")})


def _change(p, edit) -> dict:
    """Read, `edit(table)`, save (not when it returns False), under a lock: two sessions changing it at once do not
    lose one of the two."""
    from . import oslock
    from .config import _write_settings

    def busy():
        return ValueError("another ccx is changing the model table right now; try again")
    try:
        lock = oslock.take(path(p).with_suffix(".lock"), 5, busy)
    except oslock.Unlockable:
        lock = None                        # a file system without locks: as if there were no second session
    try:
        table = read(p)
        if (out := edit(table)) is False:
            return out
        table["v"], table["changes"] = 1, table.get("changes", [])[-CHANGES_KEEP:]
        _write_settings(path(p), json.dumps(table, indent=1))
        return out
    finally:
        if lock:
            oslock.let_go(lock)


def _notes(p, cfg: dict, agent: str, new: str) -> list[str]:
    """What the person should know right after `new` was put in use."""
    from . import learn
    if stale := not_followed(p, in_use(p)):
        return [f"a pick by difficulty does not follow this ({', '.join(stale)}): the hub's task-routing is older than "
                "`ccx models` (`ccx skills install`), or TASK_ROUTING_HOME points elsewhere"]
    out, tr = [], learn.module(p, "routing")
    family = tr.family(tr.load_priors(), agent, new)
    if not learn.price_usd(p, agent, new, {"input_tokens": 1_000_000}):
        paid = agent in (cfg.get("providers") or {}) or agent in (cfg.get("pay_per_token") or {})
        out.append("no price known yet, looked up again when the published list is refreshed: until then " + (
            "ccx refuses to run it, as this tool is paid per token" if paid else
            "what its runs cost shows as unknown"))
    elif family and new not in tr.published_prices():
        out.append(f"no price of its own published yet: priced as {family}")
    if new not in (tr.listed_models(agent) or {new}):
        out.append(f"{agent}'s own list on this computer does not have {new}: a pick by difficulty stays on the old model "
                   f"until it does. Check the name, or open {agent} once so that it refreshes the list")
    return out


def use(p, cfg: dict, new: str, old: str, agent: str | None = None, now: float | None = None) -> dict:
    """From now on run `new` where ccx's tables say `old`. -> {"agent", "model", "for": [what it runs in place of],
    "notes"}."""
    from . import allowlist
    new, old = new.strip(), old.strip()
    named = _named(p, cfg)
    agents = [a for a in ([agent] if agent else named) if old in named.get(a, ())]
    if len(agents) != 1:
        if done := [a for a, olds in in_use(p).items() if olds.get(old) == new and agent in (None, a)]:
            raise ValueError(f"{new} already runs in place of {old} for {' and '.join(done)}")
        have = "; ".join(f"{a}: {', '.join(sorted(named[a]))}" for a in ([agent] if agent in named else sorted(named)))
        raise ValueError(f"{old} is named for {' and '.join(sorted(agents))}: add --agent" if agents else
                         f"no table of ccx names {old!r}{f' for {agent}' if agent else ''}. Named now: {have}")
    agent = agents[0]
    if not new or new == old:
        raise ValueError("name the new model, another one than the old")
    if not allowlist.verdict(cfg, agent, new)["allowed"]:
        raise ValueError(f"{agent}:{new} is not in security.allowed_models, the list of models the person allows. "
                         "Only the person adds one to it; then run this again")

    def edit(table: dict) -> dict:
        olds = table.setdefault("use", {}).setdefault(agent, {})
        table.setdefault("changes", []).append({"at": round(now or time.time()), "agent": agent, "before": dict(olds)})
        # every name that runs `old` now, `old` itself included, runs `new`; `new` runs as itself. So no replacement
        # ever leads to another one
        roots = [k for k, v in olds.items() if v == old and k != new] + [old]
        olds.update(dict.fromkeys(roots, new))
        again = olds.pop(new, None)
        table.setdefault("seen", {}).setdefault(agent, {})[new] = roots[0]
        return {"agent": agent, "model": new, "for": roots,
                **({"no_longer_replaced": {new: again}} if again and again != old else {})}
    return {**_change(p, edit), "notes": _notes(p, cfg, agent, new)}


def back(p, cfg: dict, agent: str | None = None) -> dict:
    """Take the last change back (of `agent`, or of any). -> {"agent", "runs": {model: model that runs again},
    "notes"}."""
    from . import allowlist

    def edit(table: dict) -> dict:
        changes = table.get("changes") or []
        i = next((i for i in range(len(changes) - 1, -1, -1) if agent in (None, changes[i]["agent"])), None)
        if i is None:
            raise ValueError(f"nothing to take back{f' for {agent}' if agent else ''}: ccx runs the models it ships")
        last = changes.pop(i)
        who = last["agent"]
        was, before = table["use"].get(who) or {}, last["before"]
        table["use"][who] = before
        if not before:
            del table["use"][who]
        return {"agent": who, "runs": {k: before.get(k, k) for k in {*was, *before} if before.get(k) != was.get(k)}}
    got = _change(p, edit)
    barred = sorted(m for m in set(got["runs"].values()) if not allowlist.verdict(cfg, got["agent"], m)["allowed"])
    return {**got, "notes": [f"{', '.join(barred)}: not in security.allowed_models, so ccx will refuse to run it"]
            if barred else []}


def not_used(p, cfg: dict, agent: str, now: float | None = None) -> dict | None:
    """What the tool's own list has and no table of ccx names (nor was ever put in use): {"new": {model: when it turned
    up}, "other": [the ones that were there from the first look, or came more than NEW_DAYS ago]}. None: never asked."""
    from . import available, learn
    offered = available.offered(p, agent)
    if offered is None:
        return None
    table, now = read(p), now or time.time()
    known = {*_named(p, cfg).get(agent, ()), *table.get("seen", {}).get(agent, ()), *in_use(p).get(agent, ()),
             *(r["model"] for r in learn.module(p, "routing").load_priors()["rungs"] if r["agent"] == agent)}
    left = {m: at for m, at in offered.items() if m not in known}
    new = {m: at for m, at in left.items() if at and now - at < NEW_DAYS * 86400}
    return {"new": new, "other": [m for m in left if m not in new]}


def check_later(p, cfg: dict) -> bool:
    """routing.find_models (off as shipped): at session start, once a day, `ccx models --check` in a process of its own;
    the session does not wait for it. Returns whether one was started."""
    from .small_tasks import enabled
    stamp = p.state / "models-check.stamp"
    if not enabled(cfg, "find_models") or _touched(stamp) > time.time() - CHECK_EVERY_S:
        return False
    import subprocess
    from .config import ccx_argv
    from .winproc import BACKGROUND as flags
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text("", encoding="utf-8")          # before it runs: one that fails is not started again at every session
    subprocess.Popen([*ccx_argv(), "models", "--check"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, cwd=str(p.state), **flags)
    return True


def to_tell(p, cfg: dict) -> list[str]:
    """["codex gpt-7-sol", ...]: the new models no session was told of (`told`) yet; none with routing.find_models off."""
    from . import agents
    from .small_tasks import enabled
    if not enabled(cfg, "find_models"):
        return []
    since, out = _touched(p.state / "models-told.stamp"), []
    for agent in agents.NAMES:
        new = (not_used(p, cfg, agent) or {}).get("new") or {} if agents.get(agent).ask_models else {}
        out += [f"{agent} {m}" for m, at in new.items() if at > since]
    return out


def told(p) -> None:
    (p.state / "models-told.stamp").write_text("", encoding="utf-8")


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


def compare(p, table: dict, agent: str, old: str, pieces: list[dict] | None = None,
            now: float | None = None) -> dict | None:
    """How the model that runs for `old` has done since it was put in use, next to the one before it: judged pieces of
    real work not right the first time, like with like (kind of work and effort). {"new", "before", "judged": pieces of
    the new one so far, "n" and "bad": of them at the last look (every LOOK_EVERY pieces), "old_n" and "old_bad": the
    old one's, "expected": how many of the `n` would be wrong if both were equally good, "waiting": later pieces left out
    for now, "worse"}; "worse" None: too few to say."""
    from . import ways
    from .verdicts import SOFT_AFTER_H
    if not (found := _since(table, agent, old)):
        return None
    change, before = found
    now, new, at = now or time.time(), table["use"][agent][old], change.get("at") or 0
    if pieces is None:
        pieces = ways.pieces(p, days=(now - at) / 86400 + OLD_DAYS)
    theirs, mine, waiting = {}, [], False
    for x in sorted(pieces, key=lambda x: x.get("ts") or 0):
        who, model, effort = x.get("began") or (None, None, None)
        ts, group = x.get("ts") or 0, (x["kind"], effort)
        wrong = x["judged"] and (not x["first_right"] or x["opening_failed"] or x["attempt_failed"])
        if who != agent:
            continue
        if model == before and x["judged"] and at - OLD_DAYS * 86400 <= ts < at:
            theirs.setdefault(group, []).append(wrong)
        elif model == new and ts >= at and group in theirs:
            # wrong work is judged at once, good work often by itself after SOFT_AFTER_H: not past a piece still waiting
            waiting = waiting or not x["judged"] and now - ts < SOFT_AFTER_H * 3600
            if x["judged"] and not waiting:
                mine.append((group, wrong))
    look = mine[:len(mine) // LOOK_EVERY * LOOK_EVERY]
    groups = {g: ([w for k, w in look if k == g], theirs[g]) for g in {g for g, _ in look}}
    out = {"new": new, "before": before, "judged": len(mine), "n": len(look), "bad": sum(w for _, w in look),
           "old_n": sum(len(o) for _, o in groups.values()),
           "old_bad": sum(sum(o) for _, o in groups.values()),
           "expected": round(sum(len(n) * (sum(n) + sum(o)) / (len(n) + len(o)) for n, o in groups.values()), 1),
           "waiting": waiting, "worse": None}
    if look and out["old_n"] >= OLD_MIN:
        out["worse"] = _chance(out["bad"], [(len(n), len(o), sum(n) + sum(o)) for n, o in groups.values()]) <= CHANCE
    return out


def said(got: dict, agent: str) -> str:
    """`compare` in words."""
    wait = "; later ones wait for work not judged yet" if got["waiting"] else ""
    if got["worse"] is None:
        return (f"{got['judged']} judged pieces of work that {got['before']} was judged on too; compared with it from "
                f"{LOOK_EVERY} on" + (f", which needs {OLD_MIN} of its own ({got['old_n']})" if got["n"] else "")
                + wait)
    counts = (f"ot right the first time: {got['bad']} of {got['n']} pieces, {got['before']} before it "
              f"{got['old_bad']} of {got['old_n']}; of two equally good models it would be about {got['expected']:g} of "
              f"those {got['n']}{wait}")
    return (f"looks worse than {got['before']}. N{counts}. Go back: ccx models back --agent {agent}"
            if got["worse"] else "n" + counts)


def after_verdict(p, record: dict) -> str | None:
    """A verdict just came in: the line to show when it makes a model put in use look worse than the one before it, None
    otherwise. Said once, and again only when the share that went wrong grew (`told` in that change)."""
    ran = {(a.get("agent") or record.get("provider") or record.get("to"), a.get("model"))
           for a in record.get("attempts") or () if isinstance(a, dict)}
    for agent, old in [(a, old) for a, olds in in_use(p).items() for old, new in olds.items() if (a, new) in ran]:
        got = compare(p, read(p), agent, old)
        if not got or not got["worse"]:
            continue

        def edit(table: dict, agent=agent, old=old, got=got) -> bool:
            share = got["bad"] / got["n"]
            found = _since(table, agent, old) if table["use"].get(agent, {}).get(old) == got["new"] else None
            if not found or share <= found[0].get("told", 0):
                return False
            found[0]["told"] = share
            return True
        if _change(p, edit):
            return f"{got['new']} {said(got, agent)}"
    return None


def rows(p, cfg: dict) -> list[dict]:
    """One row per tool: {"agent", "tiers": {tier: "model effort"}, "replaced": {old: new}, "compared": {old: see
    `compare`}, "not_used": see above}."""
    uses, out = in_use(p), {}
    for name, tier in (cfg.get("tiers") or {}).items():
        for agent, row in tier.items() if isinstance(tier, dict) else ():
            if isinstance(row, dict) and row.get("model"):
                out.setdefault(agent, {})[name] = " ".join(filter(None, (row["model"], str(row.get("effort") or ""))))
    from . import agents
    can_say = [a for a in agents.NAMES if agents.get(a).ask_models]
    out.update({a: {} for a in can_say if a not in out and not_used(p, cfg, a)})
    table, pieces = read(p) if uses else {}, None
    if uses:
        from . import ways
        first = min((c.get("at") or 0 for c in table["changes"]), default=time.time())
        pieces = ways.pieces(p, days=(time.time() - first) / 86400 + OLD_DAYS)
    return [{"agent": a, "tiers": out.get(a, {}), "replaced": uses.get(a, {}),
             "compared": {old: got for old in uses.get(a, {}) if (got := compare(p, table, a, old, pieces))},
             "not_used": not_used(p, cfg, a) if a in can_say else None} for a in dict.fromkeys([*out, *uses])]
