"""The one interface of ccx as data (ccx/data/api.json, docs/api.md): the command line, the MCP tools and the web page are
to ask and answer in these calls, fields and words. This module reads it, says whether a value fits it, and what a newer
one would break. It knows nothing of how a call is answered.

A call is on `trial` until both the page and the MCP tools have used it for real; then it is `settled`. Only what a settled
call takes or gives asks for a new `version` when it breaks, and ccx translates for the version before, no further back,
until the ccx release named in `old`.

A list of words that is `closed` gets no new ones; whoever reads any other has to cope with a word it does not know. What
yes a call may ask for (`confirm`) and how it may be turned down (`errors`) are written with the call.

A type is `text`, `id`, `number`, `usd`, `flag`, `time` (seconds since 1970), `out` (what the call gives), `word:NAME`,
the name of an object, or `list:` before one of these."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

FILE = Path(__file__).resolve().parent / "data" / "api.json"
PLAIN = {"text": str, "id": str, "number": (int, float), "usd": (int, float), "flag": bool, "time": (int, float)}


def load() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def faults(spec: dict, kind: str, value, at: str = "", *, out: dict | None = None) -> list[str]:
    """What is wrong with `value` as a `kind`; [] when it fits. Also a field or word the specification does not have: ccx
    must not send one. (Who reads an answer passes over what it does not know.) `out`: the fields of the call it answers."""
    at = at or kind
    if kind.startswith("list:"):
        if not isinstance(value, list):
            return [f"{at}: not a list"]
        return [x for i, v in enumerate(value) for x in faults(spec, kind[5:], v, f"{at}[{i}]", out=out)]
    if kind.startswith("word:"):
        known = spec["words"][kind[5:]]["words"]
        return [] if isinstance(value, str) and value in known else [f"{at}: {value!r} is not one of {', '.join(known)}"]
    if kind in PLAIN:
        fits = isinstance(value, PLAIN[kind]) and isinstance(value, bool) == (kind == "flag")
        return [] if fits and not (isinstance(value, float) and not math.isfinite(value)) else [f"{at}: not a {kind}"]
    return fields_faults(spec, out or {} if kind == "out" else spec["objects"][kind]["fields"], value, at, out=out)


def fields_faults(spec: dict, fields: dict, value, at: str, *, out: dict | None = None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{at}: not an object"]
    bad = [f"{at}.{k}: not in the specification" for k in value if k not in fields]
    for name, rule in fields.items():
        if name in value:
            bad += faults(spec, rule["type"], value[name], f"{at}.{name}", out=out)
        elif not rule.get("optional"):
            bad.append(f"{at}.{name}: missing")
    return bad


def asked_faults(spec: dict, call: str, args) -> list[str]:
    """What is wrong with the arguments of a call."""
    if call not in spec["calls"]:
        return [f"{call}: no such call"]
    return fields_faults(spec, {**spec["objects"]["asked"]["fields"], **spec["calls"][call]["in"]}, args, call)


def answer_faults(spec: dict, call: str, answer) -> list[str]:
    """What is wrong with a whole answer to a call, envelope and all."""
    bad = faults(spec, "envelope", answer, call, out=spec["calls"][call]["out"])
    if not bad and ("data" in answer, "error" in answer) != (answer["ok"], not answer["ok"]):
        bad.append(f"{call}: `data` goes with ok, `error` with not ok")
    if not bad:
        rule, yes = spec["calls"][call], ((answer.get("data") or {}).get("done") or {}).get("confirm")
        if not answer["ok"] and answer["error"]["code"] not in rule["errors"]:
            bad.append(f"{call}: {answer['error']['code']} is not among its errors")
        if yes and yes["kind"] not in rule["confirm"]:
            bad.append(f"{call}: no yes of the kind {yes['kind']} is written with it")
    return bad


def _sent(old: dict, new: dict, at: str) -> list[str]:
    """Fields ccx sends: none may go, change its type, or be missing where it was always there."""
    out = []
    for name, was in old.items():
        now = new.get(name)
        if now is None:
            out.append(f"{at}.{name} is gone")
        elif now["type"] != was["type"]:
            out.append(f"{at}.{name} was {was['type']}, is {now['type']}")
        elif now.get("optional") and not was.get("optional"):
            out.append(f"{at}.{name} may be missing now")
    return out


def _taken(old: dict, new: dict, at: str) -> list[str]:
    """Fields a caller sends: what it sent before must still do."""
    out = []
    for name, was in old.items():
        if (now := new.get(name)) is None:
            out.append(f"{at}.{name} is gone")
        elif now["type"] != was["type"]:
            out.append(f"{at}.{name} was {was['type']}, is {now['type']}")
    return out + [f"{at}.{name} is asked for now" for name, now in new.items()
                  if not now.get("optional") and (name not in old or old[name].get("optional"))]


def _used(spec: dict, side: str) -> set[str]:
    """The objects and lists of words in what the settled calls take (`in`) or give (`out`), with those inside them."""
    calls = [c for c in spec["calls"].values() if c["stage"] == "settled"]
    found: set[str] = set()
    todo = [f["type"] for c in calls for f in c[side].values()] + (["asked"] if side == "in" else ["envelope"]) * bool(calls)
    while todo:
        name = todo.pop().removeprefix("list:")
        if name not in found:
            found.add(name)
            todo += [f["type"] for f in spec["objects"].get(name, {"fields": {}})["fields"].values()]
    return found


def breaks(old: dict, new: dict) -> list[str]:
    """What somebody who was written for the settled calls of `old` would trip over in `new`. Additions are none, and a call
    on trial may change as it likes."""
    out = []
    sent, taken = _used(old, "out"), _used(old, "in")
    for name, was in old["words"].items():
        if f"word:{name}" in sent | taken:
            now = new["words"].get(name, {"words": {}})
            out += [f"word {name}: {w!r} is gone" for w in was["words"] if w not in now["words"]]
            if was.get("closed") and f"word:{name}" in sent:             # what ccx only takes may grow
                out += [f"word {name}: {w!r} is new, and the list was closed" for w in now["words"] if w not in was["words"]]
                if not now.get("closed"):
                    out.append(f"word {name}: the list was closed, and is not any more")
    for name, was in old["objects"].items():
        now = new["objects"].get(name, {"fields": {}})
        found = (_sent(was["fields"], now["fields"], name) if name in sent else []) + (
            _taken(was["fields"], now["fields"], name) if name in taken else [])
        out += dict.fromkeys(found)
    for name, was in old["calls"].items():
        if was["stage"] != "settled":
            continue
        now = new["calls"].get(name)
        if now is None:
            out.append(f"call {name} is gone")
            continue
        out += _taken(was["in"], now["in"], f"{name} (asked)") + _sent(was["out"], now["out"], f"{name} (answered)")
        out += [f"{name}: {k} was {was[k]}, is {now[k]}" for k in ("stage", "kind", "who") if was[k] != now[k]]
        out += [f"{name} may ask for a yes of the kind {k!r} now" for k in now["confirm"] if k not in was["confirm"]]
    return out


def verdict(old: dict, new: dict, release: str) -> str | None:
    """Why `new` may not take the place of `old` in ccx `release`; None when it may."""
    was, now = old["version"], new["version"]
    if now < was:
        return f"the version went back from {was} to {now}"
    if now > was + 1:
        return f"the version went from {was} to {now}: one at a time"
    if now == was and (bad := breaks(old, new)):
        return f"settled calls changed and the version is still {was}: " + "; ".join(bad)
    if now > was and str(was) not in new["old"]:
        return f"version {was} is still in use: say in `old` until which ccx release it is translated"
    for v, o in old["old"].items() if now == was else ():
        until = _release(o["until"])
        if until > _release(release) and (v not in new["old"] or _release(new["old"][v]["until"]) < until):
            return f"version {v} was promised to be translated until ccx {o['until']}"
    return None


def _release(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def overdue(spec: dict, release: str) -> list[str]:
    """What is wrong with the list of versions still translated (`old`: {version: {"until": ccx release}}) in ccx `release`."""
    out = [f"version {v} is translated, only the one before {spec['version']} may be"
           for v in spec["old"] if v != str(spec["version"] - 1)]
    return out + [f"version {v} was to be translated until ccx {o['until']}: take its translation out"
                  for v, o in spec["old"].items() if _release(o["until"]) <= _release(release)]
