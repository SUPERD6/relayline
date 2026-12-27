"""`ccx held`: what ccx stopped until a person has looked, and that person's word that they did (ccx/holds.py)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .. import agents, firstchange, holds
from .. import repofiles  # noqa: F401  fills holds.fingerprints and holds.now_there: without it, run on its own
#                           (#1686), `ccx held --ok` could not say what a yes is for and kept none (#1760)
from ..lang import LANGS, current, say
from ..lead import a_person
from .common import _out
from .list_on import allowed, not_allowed


def _clean(x):
    return holds.plain(x) if isinstance(x, str) else [holds.plain(n) for n in x] if isinstance(x, list) else x


def _places(h: dict, a) -> list[dict]:
    """The hold as it is for each folder a person is asked about: the one they named, where the settings of a worktree
    may be by now, and the one it was made for."""
    kind = a.kind if h["kind"] is None else h["kind"]        # a record that cannot be read: what was asked for
    if kind not in holds.now_there:
        return [h]
    folders = [str(Path(a.path).resolve())] if a.path else []
    if h["cwd"] and h["cwd"] not in folders and os.path.isdir(h["cwd"]):
        folders.append(h["cwd"])
    return [{**h, "kind": kind, "cwd": x} for x in folders] or [h]


def _to_look_at(h: dict, a, lang: str) -> list[str]:
    """What a person is asked about: why, and what is there now."""
    at = _places(h, a)
    if at == [h] and h["kind"] not in holds.now_there:
        return [f"{h['look_at']}: {h['why']}", *holds.there(h, lang)]
    agent = agents.get(at[0]["kind"]).label
    out = [say("look_damaged", lang=lang, file=h["look_at"])] if h["kind"] is None else \
        [say("look_changed", lang=lang, agent=agent)] if h["run_id"] else []
    if gone := bool(h["cwd"]) and not os.path.isdir(h["cwd"]):           # its files may be somewhere else by now, or not yet
        out += [say("look_moved", lang=lang, folder=h["cwd"]), *h["names"]]
    found = [(x["cwd"], what) for x in at if (what := holds.there(x, lang))]
    for cwd, what in found:
        out += [f"{cwd}: " + say("look_held", lang=lang, agent=agent), *what]
    return out if found or gone else [*out, f"{at[0]['cwd']}: " + say("look_gone", lang=lang, agent=agent)]


def _content(h: dict, a) -> list[str | None]:
    return [holds.content(x) for x in _places(h, a)]


def _may_change(a, folders: list[str]) -> int:
    """The person says whether AIs may change files in these projects (ccx/firstchange.py), one by one."""
    asked, yes, on = list(dict.fromkeys(str(firstchange.project(x)) for x in folders)), [], []
    for folder in asked:
        said = firstchange.window(folder)
        if said:
            raise ValueError(f"nothing changed for {folder}: the Windows Hello window gave no yes: {said}")
        if said is None and not a_person():
            raise ValueError(f"only the person can say yes: ask them to type `{firstchange.line(folder)}` in a terminal")
        if said == "" or firstchange.yes_typed(folder):
            before = not_allowed()
            firstchange.settle(folder)
            yes.append(folder)
            on += [folder] if allowed(before) else []
    _out({"may_change": [holds.plain(x) for x in yes], "not_agreed": [holds.plain(x) for x in asked if x not in yes],
          "next": "send the job again" + ("; what is on a list goes on by itself" if on else "") if yes else "nothing changed"})
    return 0 if len(yes) == len(asked) else 2


def cmd_held(a) -> int:
    if a.ok and a.kind == firstchange.KIND:
        if folders := [a.path] if a.path else [h["cwd"] for h in holds.holds(a.kind) if h["cwd"]]:
            return _may_change(a, folders)
    found = holds.held_all(a.path, a.kind) if a.path else holds.holds(a.kind)
    if a.ok:                                                 # another question: it has a line of its own
        apart = [h for h in found if h["kind"] == firstchange.KIND]
        found = [h for h in found if h not in apart]
    shown = [{k: _clean(h.get(k)) for k in ("kind", "cwd", "look_at", "names", "why", "run_id", "at")} for h in found]
    if a.ok and not found and apart:
        _out({"held": [_clean(h["cwd"]) for h in apart], "next": "a person types, for each of these projects in which AIs may change "
              "files: " + "; ".join(firstchange.line(h["cwd"]) for h in apart)})
        return 2
    if not a.ok or not found:
        _out({"held": shown, **({"next": "a person opens each `look_at` in an editor, puts right what is not wanted, "
                                         "then types `ccx held --ok` in a terminal (`ccx held FOLDER --ok`: only that "
                                         "repository)"} if found else {"next": "nothing is held there"} if a.ok else {})})
        return 0
    if not a_person():
        raise ValueError("only a person at a terminal can say they looked: ask them to type `ccx held --ok`")
    now = [(holds.content(h), _content(h, a)) for h in found]
    lang = a.lang or current()
    for h in found:
        print(*map(holds.plain, _to_look_at(h, a, lang)), sep="\n  ", file=sys.stderr)
    print(say("look_confirm", lang=lang), end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise ValueError("nothing changed: still held")
    kept = [s for h, s, (c, there) in zip(found, shown, now) if _content(h, a) != there or not holds.let_go(h, c)]
    _out({"held": kept, "released": [s for s in shown if s not in kept],
          **({"next": "what is still held changed while you were asked: look again"} if kept else {})})
    return 0 if not kept else 2


def register(sub) -> None:
    hd = sub.add_parser("held", help="what ccx stopped until a person has looked (--ok: you looked)")
    hd.add_argument("path", nargs="?", help="only the repository this folder is in (default: all of them)")
    hd.add_argument("--kind", help="only this kind, for example git")
    hd.add_argument("--ok", action="store_true", help="you looked: go on (for a person to type, in a terminal)")
    hd.add_argument("--lang", choices=LANGS, help="the language you are asked in (default: ui.lang)")
    hd.set_defaults(fn=cmd_held)
