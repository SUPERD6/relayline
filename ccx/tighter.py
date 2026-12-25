"""What a person can write only by hand into tiers.toml, and what of it a backup may change when it is put back
(docs/backup.md, "Putting it back"): it stays as it is on this computer or gets stricter."""
from __future__ import annotations

from .config import ROLE_STRICTNESS, ROLE_UNSET, config_values

NAMECHECK = ("off", "warn", "fail")
# of a provider: what stands for "not there" in the file that goes before tiers.toml. Other parts of one just come back
NOTHING = {"args": [], "agent": "claude", "account": "", "vendor": "", "env": ""}
WHERE = ("model_provider", "name", "base_url", "env_key", "wire_api")       # of a model provider of Codex


def held(now: dict, then: dict) -> dict[tuple[str, ...], tuple[object, object]]:
    """Two configurations: this computer's, and what would be in force after the backup. -> {a setting: (what it has to
    say, what the backup said)} for each where the second goes further than the first, or may."""
    return {**_permissions(now, then), **_paid(now, then), **_roles(now, then), **_defaults(now, then)}


def new_roles(now: dict, then: dict) -> dict[tuple[str, ...], object]:
    """The defaults that come with roles this computer does not have, where they are looser than no default or a command."""
    return {("roles", "defaults", role, k): v for role, opts in _of(then, "roles", "defaults").items()
            if not _knows(now, role) and isinstance(opts, dict) for k, v in opts.items()
            if k == "check" and v or k in ROLE_STRICTNESS and _strictest(k, v, ROLE_UNSET[k]) != v}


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
    """What decides how an agent on another model API is started, where the work is sent, and what a run counts as. The
    amounts (`daily_usd`) are limits like any other, and which models it offers is no right."""
    out = {}
    for group in ("providers", "pay_per_token"):
        for name, its in _of(then, group).items():
            if not isinstance(its, dict):
                continue
            if (mine := _of(now, group).get(name)) is None:
                if (args := its.get("args")) and not _only_where(args):     # they go after `permissions`, so over it
                    out[group, name, "args"] = ([], args)
                continue
            a, b = parts(mine if isinstance(mine, dict) else {}), parts(its)
            for k in dict.fromkeys((*a, *b)):
                own = a.get(k, NOTHING.get(k[0]))
                if k[0] != "models" and not k[-1].endswith("_usd") and own is not None and b.get(k, NOTHING.get(k[0])) != own:
                    out[(group, name, *k)] = (own, b.get(k))
    return out


def _only_where(args) -> bool:
    """Do these arguments only say which server and key to use?"""
    values = config_values(args) if isinstance(args, list) else []
    return args == [x for v in values for x in ("-c", v)] and all(
        (key := v.partition("=")[0].strip().split("."))[-1] in WHERE and (len(key) == 1) == (key[0] == "model_provider")
        and key[0] in ("model_provider", "model_providers") and len(key) in (1, 3) for v in values)


def _knows(now: dict, role: str) -> bool:
    return role in _of(now, "roles") or role in _of(now, "roles", "defaults")


def _roles(now: dict, then: dict) -> dict:
    out = {}
    for role in dict.fromkeys((*_of(then, "roles"), *_of(then, "roles", "defaults"))):
        if role == "defaults" or not _knows(now, role):
            continue
        mine, its = _of(now, "roles", "defaults", role), _of(then, "roles", "defaults", role)
        for k in (*ROLE_STRICTNESS, "check"):
            unset = ROLE_UNSET.get(k, "")
            a, b = mine.get(k, unset), its.get(k, unset)
            if (want := a if k == "check" else _strictest(k, a, b)) != b:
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
