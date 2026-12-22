"""`ccx git-config`: the repositories ccx starts no git in (#1656), and a person's word that they looked."""
from __future__ import annotations

import os
import sys

from .. import gitconfig
from .common import _out, lead_identity


def cmd_git_config(a) -> int:
    held = [h for h in gitconfig.holds() if not a.path or (one := gitconfig.held(a.path)) and one["file"] == h["file"]]
    shown = [{k: h.get(k) for k in ("config", "names", "run_id", "at")} for h in held]
    if not a.ok:
        _out({"held": shown, **({"next": "open each `config` file in an editor (run no git in that repository), put "
                                         "right what is not wanted, then a person types `ccx git-config --ok`"}
                                if held else {})})
        return 0
    if not held:
        _out({"held": [], "released": []})
        return 0
    env = {k: v for k, v in os.environ.items() if k != "CCX_LEAD"}
    if (os.environ.get("CCX_LEAD") or "user") != "user" or lead_identity(env) != "user" or "CCX_PARENT_RUN" in env \
            or env.get("CCX_ROLE") == "subagent" or not sys.stdin.isatty():
        raise ValueError("only a person at a terminal can say they looked: ask them to type `ccx git-config --ok`")
    for h in held:
        print(f"{h['config']}\n  {', '.join(h['names']) or '(which settings is not known)'}", file=sys.stderr)
    print("You have looked at these files, and what they make git do is what you want? [y/N] ", end="",
          file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise ValueError("nothing changed: ccx still starts no git there")
    for h in held:
        h["file"].unlink(missing_ok=True)
    _out({"held": [], "released": shown})
    return 0


def register(sub) -> None:
    gc = sub.add_parser("git-config", help="repositories where a run changed settings that make git start a program: "
                                           "ccx starts no git there until a person has looked (--ok)")
    gc.add_argument("path", nargs="?", help="only the repository this folder is in (default: all of them)")
    gc.add_argument("--ok", action="store_true", help="you looked: let ccx use git there again (person only)")
    gc.set_defaults(fn=cmd_git_config)
