"""Starts the `ccx q run` of a list with the person's yes (`ccx q nod`) while nobody is at the keyboard: when the alarm rings
(ccx/commands/go_on.py), and at once when what the list waited for has come: an answer, or a review that was made later.
`ccx q run` goes by the yes, the caps and the permissions of that moment, as when a person types it."""
from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from pathlib import Path

from .. import autonomy, firstchange, lead, listwake, nod, overflow, personcheck, queue as wq, unattended, waitlist
from ..childenv import INBOX
from ..config import hub_env, load_config, paths
from ..queueruns import runner
from ..stop import dispatch_mark
from . import common

BG = "CCX_QUEUE_BG"             # set for a `q run` that nobody waits for, which tells the lead when it ends


def left_alone(root: Path):
    """For `nod.due` and the yes itself: asks whether the project is at L0 now."""
    return lambda: bool(autonomy.plain_l0(paths(), load_config(paths()), root))


def start(p, root: Path, e: dict, came: dict, lone: dict | None = None, **more: str):
    """(its log, the process). `e`: how that list was started before (listwake.Watch); `came`: unattended.came() of the new one;
    `lone`: {"lone": True} for one that outlives the job this process may be doing (common.detach); `more`: for its environment."""
    argv = ["q", "run", "--cwd", e["root"], *e.get("args", [])]
    word = "1" if "--max-usd" not in argv else personcheck.KEPT if e.get("no_lift") else personcheck.again(
        p, argv, str(Path(e["root"]).resolve()))
    env = {BG: word, **hub_env(p), unattended.WENT_ON: json.dumps(came), lead.BEHIND: "ccx", "CCX_UNHEARD": "1",
           overflow.ALONE: "1", **dict.fromkeys(INBOX, ""), **more}           # the inbox is of whoever brought the news
    log = wq.qdir(root) / f"run-bg-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}-by-itself.log"
    here = e["cwd"] if e.get("cwd") and Path(e["cwd"]).is_dir() else e["root"]
    return str(log), common.detach(argv, log, env, cwd=here, **(lone or {}))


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
            return True if runner(root) else afterwards(root)       # it has looked for that file already
        if e.get("ended") and nod.due(p, root, cfg, left_alone(root))["next"] == "now" and not listwake.paid(root, cfg):
            if listwake.held_up(root, e, left_alone(root)):
                listwake.wait(p, root, e)
                return False
            came = {"at": time.time(), "why": "news", "n": 1, "session": e.get("session"), "said": e.get("said")}
            start(p, root, e, came, {"lone": True}, **more)
            return True
    return False


def held_up(root: Path) -> dict | None:
    """After `news` said no: could the list go on, were its branch checked out? {"itself": it does so then, "say": in words}."""
    with contextlib.suppress(Exception):
        p = paths()
        cfg, e = load_config(p), listwake.begun(p, root)
        if nod.due(p, root, cfg, left_alone(root))["next"] == "now" and (at := listwake.held_up(root, e, left_alone(root))):
            itself = bool(waitlist.lists(p).get(listwake.key(root), {}).get("at")) and listwake.comes(p, root)
            return {"itself": itself, "say": f"nothing to do now: the list goes on {listwake.by_itself(at)}" if itself else
                    f"the list does not go on by itself: it goes on {listwake.by_hand(at)}"}
    return None


def not_allowed() -> list[Path]:
    """The lists in whose project no AI may change files yet: they may have stopped for that."""
    found = []
    with contextlib.suppress(Exception):
        for root in listwake.all_begun(paths()):
            with contextlib.suppress(Exception):
                found += [root] if firstchange.needed(root) else []
    return found


def allowed(before: list[Path]) -> bool:
    """The person said yes. Does one of `before` (`not_allowed` until then) that the yes is for go on by itself?"""
    on = False
    for root in before:
        with contextlib.suppress(Exception):
            if not firstchange.needed(root):
                nod.look_again(root)
                on = news(root) or on
    return on


def afterwards(root: Path) -> bool:
    """A `ccx q run` is over: did something come meanwhile that it has not taken up? Then that is news now."""
    with contextlib.suppress(OSError):
        if (f := listwake.news_file(paths(), root)).exists() and not runner(root):
            f.unlink(missing_ok=True)
            return news(root)
    return False
