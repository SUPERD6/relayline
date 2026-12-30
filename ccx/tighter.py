"""What a person can write only by hand into tiers.toml, and what of it a backup may change when it is put back
(docs/backup.md, "Putting it back"): what an AI may do stays as it is on this computer or gets stricter."""
from __future__ import annotations

from .config import ROLE_STRICTNESS, ROLE_UNSET, config_values

BY_HAND = ("autonomy", "claude_subagent", "codex_subagent")     # what in these has no `ccx config set` stays as it is in force
NAMECHECK = ("off", "warn", "fail")
# of a provider: what stands for "not there" in the file that goes before tiers.toml. Other parts of one just come back
NOTHING = {"args": [], "agent": "claude", "account": "", "vendor": ""}
LOOK = ("permissions", "providers", "pay_per_token", "presets", "subagents")     # what of these comes back is named
WHERE = ("name", "base_url", "env_key", "wire_api")             # of a model provider of Codex

VALUE = (str, int, float)
_PAID = {"*": {"args": list, "agent": str, "account": str, "vendor": str, "env": {"*": VALUE}, "prices": {"*": {}},
               "daily_usd": VALUE, "unknown_run_usd": (int, float)}}
SHAPE = {"permissions": {"*": {"*": list}}, "providers": _PAID, "pay_per_token": _PAID, "presets": {"*": {}}, "subagents": {},
         "roles": {"defaults": {"*": {"*": VALUE}}}, "defaults": {}, **{k: {} for k in BY_HAND}}


def held(now: dict, then: dict) -> dict[tuple[str, ...], tuple[object, object]]:
    """Two configurations: this computer's, and what would be in force after the backup. -> {a setting: (what it has to
    say, what the backup said)} for each where the second goes further than the first, or may."""
    return {**_permissions(now, then), **_paid(now, then), **_roles(now, then), **_defaults(now, then)}


def came(now: dict, then: dict, a_yes, settable) -> dict[tuple[str, ...], tuple[object, object]]:
    """What the person should look at afterwards: `then` is in force now, and one of `settable` came only where it was not set
    here. Each of those that the person changes and is another than shipped is named: which one is stricter hangs on the others
    too. -> {a setting: (its value, what it was)}"""
    out = {("providers", name): (v, None) for name, v in _of(then, "providers").items() if name not in _of(now, "providers")}
    was = parts(now)
    for k, v in {**{k: {} for k in was if ".".join(k) in settable}, **parts(then)}.items():      # {}: an empty table instead of it
        if k[:2] in out or k[2:3] == ("models",) or k in was and same(was[k], v):
            continue
        if (key := ".".join(k)) in settable:
            look = a_yes(key)
        elif k[:2] == ("roles", "defaults"):
            look = not _knows(now, k[2]) and _allows(k[3], v)
        else:
            look = k[0] in LOOK or k == ("defaults", "queue_failure_limit") or a_yes(key)
        if look:
            out[k] = (v, was.get(k))
    return out


def no_fit(x, shape: dict = None, at: tuple = ()) -> str | None:
    """The first of these settings that is a table where a value belongs, or the other way round: neither ccx nor what is
    held here could go by it."""
    shape = SHAPE if shape is None else shape
    if not isinstance(x, dict):
        return ".".join(at)
    for k, v in x.items():
        want = shape.get(k, shape.get("*"))
        if isinstance(want, dict):
            if bad := no_fit(v, want, (*at, k)):
                return bad
        elif want and not isinstance(v, want):
            return ".".join((*at, k))
    return None


def _allows(key: str, v) -> bool:
    """Does this default of a role go further than none?"""
    return bool(v) if key == "check" else key in ROLE_STRICTNESS and _strictest(key, v, ROLE_UNSET[key]) != v


def same(a, b) -> bool:
    """Do two settings say the same? For Python `true` is 1 and `false` is 0; most settings take only the one or the other."""
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    return a == b and isinstance(a, bool) == isinstance(b, bool)


def _of(x, *at: str) -> dict:
    for part in at:
        x = x.get(part) if isinstance(x, dict) else None
    return x if isinstance(x, dict) else {}


def parts(x: dict, at: tuple = ()) -> dict:
    return {k: v for n, y in x.items() for k, v in (parts(y, (*at, n)) if isinstance(y, dict) else {(*at, n): y}).items()}


def _permissions(now: dict, then: dict) -> dict:
    """Arguments of another program: ccx cannot tell which of two lines lets it do less, so this computer's stays."""
    mine, its = parts(_of(now, "permissions")), parts(_of(then, "permissions"))
    return {("permissions", *k): (v, its.get(k)) for k, v in mine.items() if not same(its.get(k), v)}


def _paid(now: dict, then: dict) -> dict:
    """How an agent on another model API is started, where the work is sent, and what its models cost. `daily_usd` is a limit
    like any other; which models it offers is no right."""
    out = {}
    for group in ("providers", "pay_per_token"):
        here = _of(now, "pay_per_token") if group == "pay_per_token" else {}       # a provider goes with its file
        for name in dict.fromkeys((*_of(then, group), *here)):
            its, mine = _of(then, group, name), _of(now, group).get(name)
            if mine is None:
                if (args := its.get("args")) and not _only_where(args):
                    out[group, name, "args"] = ([], args)
                continue
            a, b = parts(_of(mine)), parts(its)
            for k in dict.fromkeys((*a, *b)):
                nothing = "" if k[0] == "env" and len(k) == 2 else NOTHING.get(k[0])
                own = a.get(k, nothing)
                if k == ("unknown_run_usd",) and k not in a:        # then a run counts as the whole day
                    own = max(float(x.get(("daily_usd",), 0)) for x in (a, b))
                elif k[-1].endswith("_usd") or k[0] == "models":
                    continue
                if own is not None and not same(b.get(k, nothing), own):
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
            if not same(want, b) or k == "mode" and mine.get(k) == unset and k not in its:      # no mode: the words of the task decide
                out["roles", "defaults", role, k] = (want, its.get(k))
    return out


def _strictest(key: str, a, b):
    order = ROLE_STRICTNESS[key]
    return max(a, b, key=order.index) if all(any(same(x, one) for one in order) for x in (a, b)) else a


def _defaults(now: dict, then: dict) -> dict:
    mine, its = _of(now, "defaults"), _of(then, "defaults")
    deep, was = mine.get("max_depth", 1), its.get("max_depth", 1)
    look, had = mine.get("namecheck", "warn"), its.get("namecheck", "warn")
    want = {"max_depth": (min(deep, was) if type(deep) is type(was) is int else deep, was),
            "namecheck": (max(look, had, key=NAMECHECK.index) if look in NAMECHECK and had in NAMECHECK else look, had)}
    return {("defaults", k): (v, b) for k, (v, b) in want.items() if not same(v, b)}
