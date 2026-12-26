"""Starts the `ccx q run` of a list with the person's yes (`ccx q nod`) while nobody is at the keyboard: when the alarm rings
(ccx/commands/go_on.py), and at once when what the list waited for has come: an answer, or a review that was made later.
`ccx q run` goes by the yes, the caps and the permissions of that moment, as when a person types it."""
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

from .. import autonomy, lead, listwake, nod, overflow, personcheck, queue as wq, unattended
from ..config import load_config, paths
from ..queueruns import runner
from ..stop import dispatch_mark
from . import common

BG = "CCX_QUEUE_BG"             # set for a `q run` that nobody waits for, which tells the lead when it ends


def left_alone(root: Path):
    """For `nod.due` and the yes itself: asks whether the project is at L0 now."""
    return lambda: bool(autonomy.plain_l0(paths(), load_config(paths()), root))


def start(p, root: Path, e: dict, came: dict, **more: str):
    """(its log, the process). `e`: how that list was started before (listwake.Watch); `came`: unattended.came() of the new one;
    `more`: for its environment."""
    argv = ["q", "run", "--cwd", e["root"], *e.get("args", [])]
    word = personcheck.again(p, argv, str(Path(e["root"]).resolve())) if "--max-usd" in argv else "1"
    env = {BG: word, "CCX_HUB": str(p.hub), unattended.WENT_ON: json.dumps(came), lead.BEHIND: "ccx", "CCX_UNHEARD": "1",
           overflow.ALONE: "1", **more}
    log = wq.qdir(root) / f"run-bg-{time.strftime('%Y%m%d-%H%M%S')}-by-itself.log"
    here = e["cwd"] if e.get("cwd") and Path(e["cwd"]).is_dir() else e["root"]
    return str(log), common.detach(argv, log, env, cwd=here)


def news(root: Path, **more: str) -> bool:
    """What that list waited for came. Does it go on by itself? Under a yes that stands, once a person has started it: the
    `ccx q run` at work takes it up, or one starts now. Never raises: whoever brought the news has done their part."""
    if os.environ.get("CCX_NO_ALARM") or os.environ.get("CCX_PARENT_RUN"):      # of a run: the list it belongs to is at work
        return False
    with contextlib.suppress(Exception):
        p = paths()
        cfg, e = load_config(p), listwake.begun(p, root)
        if not e or dispatch_mark(p).exists() or not listwake.stands(root):
            return False
        if runner(root):
            listwake.news_file(p, root).touch()             # it may be about to end, or do a single piece: `afterwards`
            return True
        if e.get("ended") and nod.due(p, root, cfg, left_alone(root))["next"] == "now" and not listwake.paid(root, cfg):
            start(p, root, e, {"at": time.time(), "why": "news", "n": 1, "session": e.get("session"), "said": e.get("said")}, **more)
            return True
    return False


def afterwards(root: Path) -> None:
    """A `ccx q run` is over: did something come meanwhile that it has not taken up?"""
    if (f := listwake.news_file(paths(), root)).exists() and not runner(root):
        with contextlib.suppress(OSError):
            f.unlink(missing_ok=True)
        news(root)
