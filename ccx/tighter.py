"""What a person can write only by hand into tiers.toml, and what of it a backup may change when it is put back
(docs/backup.md, "Putting it back"): what an AI may do stays as it is on this computer or gets stricter."""
from __future__ import annotations

from .config import ROLE_STRICTNESS, ROLE_UNSET, config_values

BY_HAND = ("autonomy", "claude_subagent", "codex_subagent")     # what in these has no `ccx config set` stays as it is in force
NAMECHECK = ("off", "warn", "fail")
# of a provider: what stands for "not there" in the file that goes before tiers.toml. Other parts of one just come back
NOTHING = {"args": [], "agent": "claude", "account": "", "vendor": ""}
WHERE = ("name", "base_url", "env_key", "wire_api")             # of a model provider of Codex


def held(now: dict, then: dict) -> dict[tuple[str, ...], tuple[object, object]]:
    """Two configurations: this computer's, and what would be in force after the backup. -> {a setting: (what it has to
    say, what the backup said)} for each where the second goes further than the first, or may."""
    return {**_permissions(now, then), **_paid(now, then), **_roles(now, then), **_defaults(now, then)}


def came(now: dict, then: dict, a_yes) -> dict[tuple[str, ...], object]:
    """What the person should look at afterwards: `then` is what is in force now, and differs in these from what was."""
    out = {("providers", name): v for name, v in _of(then, "providers").items() if name not in _of(now, "providers")}
    was = parts(now)
    for k, v in parts(then).items():
        if k[:2] in out or k[2:3] == ("models",) or k in was and was[k] == v:
            continue
        if k[:2] == ("roles", "defaults"):
            if len(k) == 4 and not _knows(now, k[2]) and (k[3] == "check" and v or k[3] in ROLE_STRICTNESS and _strictest(k[3], v, ROLE_UNSET[k[3]]) != v):
                out[k] = v
        elif k[0] in ("permissions", "providers", "pay_per_token", "presets") or a_yes(".".join(k)):
            out[k] = v
    return out


def _of(x, *at: str) -> dict:
    for part in at:
        x = x.get(part) if isinstance(x, dict) else None
    return x if isinstance(x, dict) else {}


def parts(x: dict, at: tuple = ()) -> dict:
    return {k: v for n, y in x.items() for k, v in (parts(y, (*at, n)) if isinstance(y, dict) else {(*at, n): y}).items()}


def _permissions(now: dict, then: dict) -> dict:
    """Arguments of another program: ccx cannot tell which of two lines lets it do less, so this computer's stays."""
    mine, its = parts(_of(now, "permissions")), parts(_of(then, "permissions"))
    return {("permissions", *k): (v, its.get(k)) for k, v in mine.items() if its.get(k) != v}


def _paid(now: dict, then: dict) -> dict:
    """How an agent on another model API is started, where the work is sent, and what its models cost. `daily_usd` is a limit
    like any other; which models it offers is no right."""
    out = {}
    for group in ("providers", "pay_per_token"):
        for name, its in _of(then, group).items():
            mine = _of(now, group).get(name)
            if mine is None:
                if (args := _of(its).get("args")) and not _only_where(args):
                    out[group, name, "args"] = ([], args)
                continue
            a, b = parts(_of(mine)), parts(_of(its))
            for k in dict.fromkeys((*a, *b)):
                nothing = "" if k[0] == "env" and len(k) == 2 else NOTHING.get(k[0])
                own = a.get(k, nothing)
                if k == ("unknown_run_usd",) and k not in a:        # then a run counts as the whole day
                    own = a.get(("daily_usd",))
                elif k[-1].endswith("_usd") or k[0] == "models":
                    continue
                if own is not None and b.get(k, nothing) != own:
                    out[(group, name, *k)] = (own, b.get(k))
    return out


def _only_where(args) -> bool:
    """Do these arguments only say which server and key to use?"""
    values = config_values(args) if isinstance(args, list) else []
    keys = [v.partition("=")[0].strip().split(".") for v in values]
    return args == [x for v in values for x in ("-c", v)] and all(
        k == ["model_provider"] or len(k) == 3 and k[0] == "model_providers" and k[2] in WHERE for k in keys)


def _knows(now: dict, role: str) -> bool:
    return role in _of(now, "roles") or role in _of(now, "roles", "defaults")


def _roles(now: dict, then: dict) -> dict:
    """A role the backup does not have may still be one of a project, which goes by the defaults that are set here."""
    out = {}
    for role in dict.fromkeys((*_of(then, "roles"), *_of(then, "roles", "defaults"), *_of(now, "roles", "defaults"))):
        if role == "defaults" or not _knows(now, role):
            continue
        mine, its = _of(now, "roles", "defaults", role), _of(then, "roles", "defaults", role)
        for k in (*ROLE_STRICTNESS, "check"):
            unset = ROLE_UNSET.get(k, "")
            a, b = mine.get(k, unset), its.get(k, unset)
            want = a if k == "check" else _strictest(k, a, b)
            if want != b or k == "mode" and mine.get(k) == unset and k not in its:      # no mode: the words of the task decide
                out["roles", "defaults", role, k] = (want, its.get(k))
    return out


def _strictest(key: str, a, b):
    order = ROLE_STRICTNESS[key]
    return max(a, b, key=order.index) if a in order and b in order else a


def _defaults(now: dict, then: dict) -> dict:
    mine, its = _of(now, "defaults"), _of(then, "defaults")
    deep, was = mine.get("max_depth", 1), its.get("max_depth", 1)
    look, had = mine.get("namecheck", "warn"), its.get("namecheck", "warn")
    want = {"max_depth": (min(deep, was) if type(deep) is type(was) is int else deep, was),
            "namecheck": (max(look, had, key=NAMECHECK.index) if look in NAMECHECK and had in NAMECHECK else look, had)}
    return {("defaults", k): (v, b) for k, (v, b) in want.items() if v != b}
