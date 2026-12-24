"""A queue with the person's yes to the whole list (`ccx q nod`, ccx/nod.py) that goes on by itself: the other half of
ccx/standby.py, with the same switch (`run.go_on`), alarm and rules. nod.due says when a list can go on, and `ccx q run` does the
work; this module keeps the alarm for it. Without that yes no queue goes on by itself, and what waits for an answer or a
yes of its own keeps waiting."""
from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path

from . import nod, oslock, queue as wq, standby, waitlist
from .config import load_config
from .queueruns import runner
from .receipt import clock
from .stop import dispatch_mark

BEAT_S = 60.0                   # a sign of life of the `q run` at work, as delegate's for a run
WHY = {"limit": "quota"}        # why it waited -> why it was started, for receipt.alone; anything else: tried again


class Watch:
    """While one `ccx q run` works by the yes: the alarm for its list is there."""

    def __init__(self, p, root: Path, how: dict, came: dict | None):
        """`how`: {"args", "cwd", "session"} to start it again; `came`: standby.came() of this one, or None."""
        self.p, self.key, self.stop, self.thread, self.begun, self.said = p, str(root), threading.Event(), None, False, False
        self.entry = {**how, "at": None, "n": (came or {}).get("n", 0)}

    def begin(self) -> None:
        """This process holds the queue now."""
        self.begun = True
        if os.environ.get("CCX_PARENT_RUN"):            # inside a run, which itself does not go on by itself
            return
        with contextlib.suppress(OSError, ValueError, oslock.Busy):     # `end` says so when it matters
            if not standby.on(self.p, load_config(self.p)):
                return
            _beat(self.p, self.key)
            _put(self.p, self.key, self.entry)
            self.thread = threading.Thread(target=self._live, name="ccx-listwake", daemon=True)
            self.thread.start()

    def _live(self) -> None:
        while not self.stop.wait(BEAT_S):
            with contextlib.suppress(OSError):
                _beat(self.p, self.key)

    def end(self, due: dict) -> str | None:
        """It is over, or was refused before it began; `due`: what nod.ends says of the list. -> when it goes on by itself, or
        why not, in words; None where there is nothing to say."""
        self._still()
        self.said = True
        if os.environ.get("CCX_PARENT_RUN"):
            return None
        try:
            cfg = load_config(self.p)
            if not standby.on(self.p, cfg):
                waitlist.clear(self.p, why="it was switched off")
                return None
            at, why = _when(Path(self.key), cfg, due)
            if self.begun or not runner(Path(self.key)):        # else another `q run` works on it, and sees to it
                _put(self.p, self.key, at and {**self.entry, **at})
        except (OSError, ValueError, oslock.Busy) as e:
            at, why = None, str(e)[:300] if due["next"] == "at" else None       # `ccx doctor` sees an alarm left behind
        return words(at) if at else f"not by itself: {why}" if why else None

    def over(self) -> None:
        """This process lets go of the queue. One that ended without a word was interrupted by a person (Ctrl+C), or `end` comes
        yet."""
        self._still()
        if self.thread and not self.said:
            with contextlib.suppress(OSError, ValueError, oslock.Busy):
                _put(self.p, self.key, None)

    def _still(self) -> None:
        self.stop.set()
        if self.thread:
            self.thread.join(10)


def words(e: dict) -> str | None:
    return f"by itself at {clock(e['at'])}; not wanted: ccx q nod --off" if e.get("at") else None


def _beat(p, key: str) -> None:
    f = standby.list_beat(p, key)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.touch()


def _put(p, key: str, e: dict | None) -> None:
    """That list as it is now, None: off it; and the alarm that this needs."""
    with waitlist.lock(p):
        got = waitlist.read(p)
        if e:
            got["lists"][key] = e
        elif got["lists"].pop(key, None) is None:
            return
        try:
            waitlist.arm(p, got)
        except OSError:                                 # without this one: nothing may stay behind for it
            if e and e["at"]:
                del got["lists"][key]
                with contextlib.suppress(OSError):
                    waitlist.arm(p, got)
            raise
        finally:
            waitlist.write(p, got)
    if not (e and e["at"] is None):
        standby.list_beat(p, key).unlink(missing_ok=True)


def _when(root: Path, cfg: dict, due: dict) -> tuple[dict | None, str | None]:
    """(when that list goes on by itself, for its entry, why not although it could). The computer is woken only for the end of a
    limit that a tool named; before that the list is tried now and then while the computer is on. One that ended with more to do
    (`--once`, Ctrl+C) was ended so by a person."""
    if due["next"] != "at":
        return None, None
    if who := _paid(root, cfg):
        return None, who
    back = due["named"] + standby.MARGIN_S if due.get("named") else None
    at = back if back and due["at"] >= due["named"] else due["at"]
    if at > time.time() + standby.ALARM_DAYS * 86400:
        return None, "its limit is back only in more than a week"
    return {"at": at, "why": due["why"], "quiet": at != back, "wake": back if at != back else None}, None


def _paid(root: Path, cfg: dict) -> str | None:
    """Who of the list is, or may be, billed per token."""
    if (cfg.get("routing") or {}).get("auto_paid") is True:
        return "ccx may give a piece to a tool that is billed per token (routing.auto_paid)"
    q = wq.load(root)
    yes = nod.standing(q)
    for i in q["order"] if yes else ():
        it = q["items"][i]
        if it["status"] in nod.OPEN and yes.allows(it) and (who := standby.paid({k: it.get(k) for k in ("to", "mode")}, cfg)):
            return f"{i}: {who}"
    return None


# ---------------------------------------------------------------- the alarm rang
def due(p, cfg: dict, failed, now: float | None = None) -> tuple[list[dict], list[str]]:
    """([{"key": its folder, "root", "to", "why", "cut"}] of the lists that go on now, [those that never will]), as
    standby.due. One that has to wait longer is put off here."""
    now, go, never = now or time.time(), [], []
    for key, e in waitlist.lists(p).items():
        with failed(key):
            one = _due(p, cfg, key, e, now)
            if one is None:
                never.append(key)
            elif one:
                go.append(one)
    return go, never


def _due(p, cfg: dict, key: str, e: dict, now: float) -> dict | None:
    """What goes on, {}: it waits or is at work, None: it never will."""
    root, at = Path(key), e.get("at")
    if at and at > now or runner(root):
        return {}
    cut = standby.list_cut(p, key, e) if not at or e.get("cut") else None
    since = cut or at
    if not since or now - since > standby.KEEP_S:
        return None
    one = {"key": key, "root": root, "to": None, "why": "restart" if cut else WHY.get(e.get("why"), "again"), "cut": cut}
    if not root.is_dir():                               # a drive may not be there yet after a restart: go_on.py waits
        return None if os.path.exists(root.anchor) else one
    said = nod.due(p, root, cfg)
    if said["next"] == "no" or _paid(root, cfg):
        return None
    if said["next"] == "at" and said["at"] > now:
        later = _when(root, cfg, said)[0]
        _put(p, key, later and {**e, **later})
        return {}
    items = wq.load(root)["items"]
    return {**one, "to": next((items[i]["to"] for i in said["ids"] if items[i].get("to")), None)}


def starts(p, one: dict) -> tuple[dict, dict] | None:
    """May its `ccx q run` start now? (how it was started, standby.came() for the new one). `q run` itself looks at all the rest
    at that moment, and does nothing without the person's yes."""
    key = one["key"]
    with waitlist.lock(p):                              # a stop meanwhile waits for it
        got = waitlist.read(p)
        e = got["lists"].get(key)
        if not e or not standby.on(p, load_config(p)) or dispatch_mark(p).exists() or not nod.standing(wq.load(one["root"])):
            return None
        _beat(p, key)
        n = (e.get("n") or 0) + 1
        got["lists"][key] = {**e, "at": None, "cut": None, "new": True, "n": n}
        waitlist.write(p, got)
    return e, {"at": time.time(), "why": one["why"], "n": n}


def refused(p, key: str) -> bool:
    """The `q run` that was started is over: did it end before it could say how the list stands?"""
    return bool(waitlist.lists(p).get(key, {}).get("new"))
