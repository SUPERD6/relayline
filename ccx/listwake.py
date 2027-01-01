"""A queue with the person's yes to the whole list (`ccx q nod`, ccx/nod.py) that goes on by itself: the other half of
ccx/standby.py, with the same switch (`run.go_on`), alarm and rules. nod.due says when a list can go on, and `ccx q run` does the
work; this module keeps the alarm for it. Without that yes no queue goes on by itself, and what waits for an answer or a
yes of its own keeps waiting."""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import alarm, nod, oslock, outside, queue as wq, standby, waitlist
from .agents import all_adapters
from .childenv import INBOX, NATIVE_OWN
from .config import load_config
from .gitpaths import canonical
from .gitstate import git
from .jsonfile import atomic_json
from .nested import inside_job
from .queuerules import mode_of
from .queueruns import runner
from .receipt import clock
from .runners import without_launcher_vars
from .stop import dispatch_mark
from .winproc import BACKGROUND, ON_ITS_OWN

HELD_S = 1800.0                 # how long a list with another branch in its folder waits for the next look
BEAT_S = 60.0                   # a sign of life of the `q run` at work, as delegate's for a run
OFF = "not by itself: `ccx config set run.go_on lists` once, and it goes on when its time has come"
WHY = {"limit": "quota", "branch": "branch"}        # why it waited -> why it was started, for receipt.alone; anything else: tried again


class Watch:
    """While one `ccx q run` works by the yes: the alarm for its list is there."""

    def __init__(self, p, root: Path, how: dict, came: dict | None, once: bool = False, left_alone=lambda: False):
        """`how`: {"args", "said" (when a person did), "cwd", "session", "agreed" ({id: what it says} of the
        pieces for which a person agreed to these args in the Windows Hello window), "no_lift" (what was typed raised
        no cap)} to start it again; `came`: unattended.came() of this one, or None; `once`: a person wants no more than this
        round; `left_alone`: for nod.standing."""
        self.left_alone = left_alone
        self.p, self.key, self.root, self.once = p, key(root), canonical(root), once
        self.stop, self.thread, self.begun, self.said = threading.Event(), None, False, False
        self.came, self.off = bool(came) and came.get("why") != "news", False   # off: called off right after the alarm started it
        # a person's own `q run` goes by what is checked out now, one that ccx starts by what was when the last one ended
        self.itself = bool(came)
        old = (waitlist.lists(p).get(self.key) or begun(p, root)) if came else {}
        was = old.get("branch") if came else checked_out(self.root)
        self.entry = {**how, "root": str(self.root), "at": None, "n": (came or {}).get("n", 0), "branch": was,
                      "logins": old.get("logins") or [] if came else logins()}

    def elsewhere(self) -> str | None:
        """For Nod.elsewhere. Whether it goes on by itself, only `end` can say."""
        return (at := elsewhere(self.root, self.entry) if self.itself else None) and by_hand(at)

    def begin(self) -> None:
        """This process holds the queue now. ValueError: it was called off since the alarm started it."""
        with contextlib.suppress(OSError):
            self.off = self.came and self.key not in waitlist.lists(self.p)
        if self.off:
            raise ValueError("this list was to go on by itself, and somebody stopped that at this very moment")
        self.begun = True
        if os.environ.get("CCX_PARENT_RUN"):            # inside a run, which itself does not go on by itself
            return
        self._note(ended=False)
        with contextlib.suppress(OSError):
            news_file(self.p, self.root).unlink(missing_ok=True)
        with contextlib.suppress(OSError, ValueError, oslock.Busy):     # `end` says so when it matters
            if not standby.on(self.p, load_config(self.p)):
                return
            if self.once:                               # not the rest after a power cut either
                _put(self.p, self.key, None)
            else:
                self.thread = threading.Thread(target=self._live, name="ccx-listwake", daemon=True)
                self.thread.start()
                _put(self.p, self.key, self.entry)

    def _live(self) -> None:
        while not self.stop.wait(BEAT_S):
            with contextlib.suppress(OSError):          # not there: the list was called off
                os.utime(waitlist.beat(self.p, self.key))

    def end(self, due: dict) -> str | None:
        """It is over, or was refused before it began; `due`: what nod.ends says of the list. -> when it goes on by itself, or
        why not, in words; None where there is nothing to say."""
        self._still()
        self.said = True
        moved = self.itself and held_up(self.root, self.entry, self.left_alone)
        if not self.itself or not self.entry["branch"]:     # as a person's own leaves it
            self.entry["branch"] = checked_out(self.root) or self.entry["branch"]
        if os.environ.get("CCX_PARENT_RUN"):
            return None
        if self.begun:
            self._note(ended=True, over=due["why"] in ("done", "no nod"))
        at = why = None
        kept = {}
        try:
            cfg = load_config(self.p)
            if not standby.on(self.p, cfg):
                waitlist.clear(self.p, why="it was switched off")
                return OFF if standby.may(self.p) and not self.once and due["next"] in ("now", "at") else None
            if not self.once:
                at, why = _when(self.root, cfg, due)
                at = at and moved and _put_off(time.time() + HELD_S) or at
            if self.begun or not self.once and not runner(self.root):       # else another `q run` works on it, and sees to it
                if not _put(self.p, self.key, at and {**self.entry, **at, "since": time.time()}):
                    at = None
            kept = at and waitlist.lists(self.p).get(self.key)
        except (OSError, ValueError, oslock.Busy) as e:
            at, why = None, str(e)[:300] if due["next"] != "no" else None       # `ccx doctor` sees an alarm left behind
        return words(self.p, kept or {**self.entry, **at}, self.left_alone) if at else f"not by itself: {why}" if why else None

    def over(self) -> None:
        """This process lets go of the queue. One that ended without a word was interrupted by a person (Ctrl+C), or `end` comes
        yet."""
        self._still()
        self.begun = False                              # the next one may be at work before `end` comes
        if self.thread and not self.said:
            with contextlib.suppress(OSError, ValueError, oslock.Busy):
                _put(self.p, self.key, None)

    def _note(self, ended: bool, over: bool = False) -> None:
        """For `begun`. No more than this round: nor when an answer comes."""
        note_begun(self.p, self.root, None if self.once or over else {**self.entry, "ended": ended})

    def _still(self) -> None:
        self.stop.set()
        if self.thread:
            self.thread.join(10)


def key(root: Path) -> str:
    """The same for a folder however it is written."""
    return os.path.normcase(canonical(root))


def checked_out(root: Path) -> str | None:
    """The branch that is checked out there, or the commit where that is on none; None: no git, or it cannot say."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        on = git(root, "symbolic-ref", "-q", "HEAD")
        on = on if on.returncode != 1 else git(root, "rev-parse", "-q", "--verify", "HEAD")
        return on.stdout.strip() or None if on.returncode == 0 else None
    return None


def _only_commits(root: Path, was: str) -> bool:
    """Has nothing but commits made there moved HEAD on from `was`? No when git's log of it does not say."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        for line in git(root, "log", "-g", "--no-show-signature", "-n", "1000", "--format=%H %gs", "HEAD", "--").stdout.splitlines():
            at, _, how = line.partition(" ")
            how = outside.how(how)
            if at == was:
                return True
            if not how.startswith(("commit", "cherry-pick", "revert", "merge ")):
                return False
            if how == "cherry-pick: fast-forward" or how.startswith("merge ") and ": Fast-forward" in how:
                return False                            # on to a commit made elsewhere
    return False


def elsewhere(root: Path, e: dict) -> tuple[str, str] | None:
    """(what was checked out when that list stopped, what is now), in words, if that is something else; None: it is as it was, or
    nobody knows."""
    if not (was := e.get("branch")) or was == (now := checked_out(root)):
        return None
    if now and "refs/" not in was + now and _only_commits(root, was):
        return None                                     # on no branch, then and now: a piece committed there
    was, now = (x and (f"branch {x.removeprefix('refs/heads/')}" if x.startswith("refs/") else f"commit {x[:10]}") for x in (was, now))
    return was, now or "nothing git can name"


def held_up(root: Path, e: dict, left_alone=lambda: False) -> tuple[str, str] | None:
    """`elsewhere`, for a list with a piece that would change files there."""
    q = wq.load(root)
    return elsewhere(root, e) if (yes := nod.standing(q, left_alone)) and yes.writes(q) else None


def comes(p, root: Path) -> bool:
    """Will the alarm start a list it has an entry for: is that switched on, and is this one not billed per token?"""
    with contextlib.suppress(OSError, ValueError, AttributeError, TypeError):       # settings nobody can read: not promised
        cfg = load_config(p)
        return standby.wanted(cfg) and not paid(root, cfg)
    return False


def by_itself(at: tuple[str, str]) -> str:
    return f"by itself only once {at[0]} is checked out again (now: {at[1]}); to go on here, a person runs `ccx q run`"


def by_hand(at: tuple[str, str]) -> str:
    return f"with `ccx q run`, once {at[0]} is checked out again (now: {at[1]}) or, if a person wants that, here"


def _put_off(at: float) -> dict:
    return {"at": at, "why": "branch", "quiet": True, "wake": None}


def wait(p, root: Path, e: dict) -> None:
    """What that list waited for came while another branch is checked out: from now on it waits for its own. `e`: as `begun`."""
    if standby.on(p, load_config(p)):
        now = time.time()
        _put(p, key(root), {**{k: v for k, v in e.items() if k != "ended"}, "n": 0, **_put_off(now + HELD_S), "since": now})


def words(p, e: dict, left_alone=lambda: False) -> str | None:
    """How it goes on, as its entry, its folder and the settings are now; None: it does not wait."""
    if not e.get("at"):
        return None
    at = held_up(root := Path(e["root"]), e, left_alone)
    if not comes(p, root):
        return at and by_hand(at)
    if alarm.here() and not e.get("no_alarm"):
        when = f"by itself at {clock(e['at'])}"
    else:                                               # nothing rings: `kick`
        when = f"by itself after {clock(e['at'])}, once a conversation begins or ccx's page (`ccx ui`) is open" + (
            f" ({e['no_alarm']})" if e.get("no_alarm") else "")
    return f"{by_itself(at) if at else when}; not wanted: ccx q nod --off"


def kick(p) -> bool:
    """Somebody is there: a conversation began, or ccx's page is open. A list whose time has come, or that a restart cut off, goes
    on now, as when the alarm rings (commands/go_on.py, which looks at everything anew): there may be no alarm. Never raises."""
    with contextlib.suppress(Exception):
        if os.environ.get("CCX_PARENT_RUN") or not (lists := waitlist.lists(p)) or not standby.on(p, load_config(p)):
            return False
        if any(standby.list_gone(p, k, e) for k, e in lists.items()):       # its window was closed: after a restart nobody could tell
            with contextlib.suppress(OSError, oslock.Busy):
                _put(p, "", None)
            lists = waitlist.lists(p)
        now = time.time()
        go = [e for k, e in lists.items() if ((e["at"] <= now) if e.get("at") else standby.list_cut(p, k, e)) and not runner(Path(e["root"]))]
        if not go or inside_job(p, sure=True):
            return False
        with oslock.hold(p.state / "go-on-work.lock", 0.0, "going on by itself"):
            pass                                        # else (Busy) one is at work, and sees to these when it can
        _ring(p, set.intersection(*(set(e.get("logins") or ()) for e in go)))
        return True
    return False


def logins() -> list[str]:
    """The names of the variables here that say with whose login, or where, an AI tool works."""
    return sorted({k.upper() for k in os.environ} & {n for names in NATIVE_OWN.values() for n in names})


def _ring(p, may_have: set[str]) -> None:
    """What the alarm starts, in a process that is nobody's child. It is not of the conversation or page that happens to be open: no
    word of which that is, and no login (a key billed per token, say) but those the lists had when they were started."""
    drop = {*INBOX, "CCX_LEAD", "CCX_LEAD_SESSION", *(set(logins()) - may_have), *(k for ad in all_adapters() for k in (*ad.lead_env, *ad.session_env))}
    env = {k: v for k, v in without_launcher_vars(os.environ).items() if k.upper() not in drop}
    subprocess.run([sys.executable, "-I", "-S", "-c", ON_ITS_OWN, sys.executable, *waitlist.command(p)], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=p.state, env=env, timeout=30, **BACKGROUND)


def while_open(p, over: threading.Event) -> None:
    """`kick`, now and as long as ccx's page is open."""
    kick(p)
    while not over.wait(BEAT_S):
        kick(p)


def agreed(p, root: Path, args: list[str]) -> dict:
    """For a `q run` that ccx started: what its entry says of the person's yes to these very args."""
    e = waitlist.lists(p).get(key(root)) or begun(p, root)
    return e["agreed"] if e.get("args") == args and isinstance(e.get("agreed"), dict) else {}


def _begun(p, k: str) -> Path:
    return waitlist.beat(p, k).with_suffix(".begun")


def news_file(p, root: Path) -> Path:
    """There while a `ccx q run` is at work and what the list waited for has come meanwhile."""
    return waitlist.beat(p, key(root)).with_suffix(".news")


def note_begun(p, root: Path, e: dict | None) -> None:
    with contextlib.suppress(OSError):                  # then a person starts it, as before
        atomic_json(_begun(p, key(root)), e) if e else _begun(p, key(root)).unlink(missing_ok=True)


def begun(p, root: Path) -> dict:
    """How a person started that list under its yes, as in Watch: for the time when what it waits for comes, with the switch on or
    off. "ended": that `ccx q run` came to its end by itself; without it, and nobody at work, it was cut off or interrupted.
    {}: nobody did, or it was stopped."""
    try:
        e = json.loads(_begun(p, key(root)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return e if isinstance(e, dict) and e.get("root") == str(canonical(root)) else {}


def all_begun(p) -> list[Path]:
    """The folders of the lists that have one."""
    found = []
    for f in sorted(p.state.glob("list-*.begun")):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            found.append(Path(json.loads(f.read_text(encoding="utf-8"))["root"]))
    return [x for x in found if begun(p, x)]


def tidy(p, where) -> None:
    """After any `ccx q` command: a list with nothing left to go on with (taken back, or a person settled the rest) needs no
    alarm, nor does one whose window was closed. `where()`: its folder. Never raises."""
    with contextlib.suppress(Exception):                # what the command itself did and said counts
        lists, began = waitlist.lists(p), any(p.state.glob("list-*.begun"))
        if not lists and not began:
            return
        root = where()
        if began and (e := begun(p, root)) and not e.get("ended") and not runner(root):
            note_begun(p, root, None)
        if (mine := lists.get(key(root))) and not runner(root) and nod.due(p, root, load_config(p))["next"] == "no":
            _put(p, key(root), None, mine)
        elif any(standby.list_gone(p, k, e) for k, e in lists.items()):
            _put(p, "", None)                           # `standby.look` in it takes them off


def called_off(p) -> None:
    """After a `ccx stop`: a list whose yes it ended needs no alarm, also when its `q run` was gone and could not see to it. What
    cannot be read or written now is looked at when the alarm rings."""
    with contextlib.suppress(OSError):
        for k, e in waitlist.lists(p).items():
            with contextlib.suppress(OSError, ValueError, TypeError, KeyError, AttributeError, oslock.Busy):
                if (root := Path(e["root"])).is_dir() and not runner(root) and not stands(root):
                    _put(p, k, None, e)


def _put(p, k: str, e: dict | None, seen: dict | None = None) -> bool:
    """That list as it is now, None: off it; and the alarm that this needs. `seen`: nothing, if it does not stand there
    like that any more. False: it may not go on by itself now, so it is off."""
    with waitlist.lock(p):
        got = waitlist.read(p)
        if seen is not None and not waitlist.same(got["lists"].get(k), seen):
            return False
        ok = True
        if e and e["at"]:                               # called off just now, by whoever waited for this lock or had it before
            ok = standby.on(p, load_config(p)) and not dispatch_mark(p).exists() and stands(Path(e["root"]))
        if e and ok:
            got["lists"][k] = dict(e)
            if e["at"] is None:
                _beat(p, k)
        else:
            got["lists"].pop(k, None)
        standby.look(p, got)
        try:
            waitlist.arm_or_say(p, got)
        except OSError:
            if k not in got["lists"]:                   # that one goes on without
                raise
        finally:
            waitlist.write(p, got)
    return ok


def stands(root: Path) -> bool:
    """The yes stands: neither taken back nor ended by `ccx stop`."""
    yes = nod.standing(wq.load(root))
    return bool(yes) and not yes.halted


def _beat(p, k: str) -> None:
    f = waitlist.beat(p, k)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.touch()


def _last_beat(p, k: str, cut: float) -> float:
    with contextlib.suppress(OSError):
        return min(cut, waitlist.beat(p, k).stat().st_mtime)
    return cut


def _when(root: Path, cfg: dict, due: dict) -> tuple[dict | None, str | None]:
    """(when that list goes on by itself, for its entry, why not although it could). The computer is woken only for the end of a
    limit that a tool named; before that the list is tried now and then while the computer is on. One that got further and then
    could not go on (a full disk, say) is tried again as one that got nowhere is for the first time."""
    if due["next"] == "now":
        due = {"at": time.time() + nod.WAIT_S, "why": "held up"}
    elif due["next"] != "at":
        return None, None
    if who := paid(root, cfg):
        return None, who
    back, at = due["named"] + standby.MARGIN_S if due.get("named") else None, due["at"]
    sure = back and at >= due["named"]                  # it is not tried before that end
    at = max(at, back) if sure else at
    if at > time.time() + standby.ALARM_DAYS * 86400:
        return None, "its limit is back only in more than a week"
    return {"at": at, "why": due["why"], "quiet": not sure, "wake": None if sure else back}, None


def paid(root: Path, cfg: dict) -> str | None:
    """Who of the list is, or may be, billed per token."""
    if (cfg.get("routing") or {}).get("auto_paid") is True:
        return "ccx may give a piece to a tool that is billed per token (routing.auto_paid)"
    q = wq.load(root)
    yes = nod.standing(q)
    for i in q["order"] if yes else ():
        it = q["items"][i]
        if it["status"] not in nod.OPEN or not yes.allows(it):
            continue
        mode = mode_of(it)["mode"]
        if who := standby.paid({"to": it.get("to"), "agent": it.get("agent"), "mode": mode}, cfg):
            return f"{i}: {who}"
    return None


# ---------------------------------------------------------------- the alarm rang
def due(p, cfg: dict, failed, works, again: float, left_alone) -> list[dict]:
    """[{"key", "root", "to", "why", "cut", "seen"}] of the lists that go on now, as standby.due; `works`: those go_on.py has
    started. One that never will is taken off here, and one that has to wait longer is put off: until `again` where somebody
    works on it.
    `left_alone(root)`: for nod.due."""
    now, go = time.time(), []
    for k, e in waitlist.lists(p).items():
        if k in works or (e.get("at") or 0) > now:
            continue
        with failed(k):
            if not e.get("cut") and (cut := standby.list_cut(p, k, e)):      # later nobody could tell
                if not alarm.here() and now - _last_beat(p, k, cut) > standby.KEEP_S:       # when it began anew says nothing of when it stopped
                    _put(p, k, None, e)
                    continue
                seen, e = e, {**e, "cut": cut}
                if not _put(p, k, e, seen):
                    continue
            if runner(Path(e["root"])):
                if e.get("at") or e.get("new") or e.get("cut"):         # a person started one, which does not go by the yes
                    _put(p, k, {**e, "at": again, "quiet": True, "new": None}, e)
                continue
            one = _due(p, cfg, k, e, now, left_alone, again)
            if one is None:
                _put(p, k, None, e)
            elif one:
                go.append(one)
    return go


def _due(p, cfg: dict, k: str, e: dict, now: float, left_alone, again: float | None = None) -> dict | None:
    """What goes on, {}: it waits, None: it never will. `again`: the next look at one that waits for its branch."""
    root = Path(e["root"])
    cut = e.get("cut")
    since = cut or e.get("since")
    if not since or now - since > standby.KEEP_S:
        return None
    one = {"key": k, "root": root, "to": None, "why": "restart" if cut else WHY.get(e.get("why"), "again"), "cut": cut, "seen": e}
    if not root.is_dir():                               # a drive may not be there yet after a restart: go_on.py waits
        return None if os.path.exists(root.anchor) else one
    said = nod.due(p, root, cfg, left_alone(root))
    if said["next"] == "no" or paid(root, cfg):
        return None
    if held_up(root, e, left_alone(root)):
        _put(p, k, {**e, **_put_off(again or now + HELD_S), "since": since}, e)
        return {}
    if said["next"] == "at" and said["at"] > now:
        later = _when(root, cfg, said)[0]
        _put(p, k, later and {**e, **later, "cut": None, "since": since}, e)
        return {}
    items = wq.load(root)["items"]
    return {**one, "to": next((items[i]["to"] for i in said["ids"] if items[i].get("to")), None)}


def starts(p, one: dict) -> tuple[dict, dict] | None:
    """May its `ccx q run` start now? (how it was started, unattended.came() for the new one). `q run` itself looks at all the rest
    at that moment, and does nothing without the person's yes."""
    with waitlist.lock(p):                              # a stop meanwhile waits for it
        got = waitlist.read(p)
        e = got["lists"].get(one["key"])
        if (not waitlist.same(e, one["seen"]) or not standby.on(p, load_config(p)) or dispatch_mark(p).exists() or runner(one["root"])
                or not stands(one["root"])):
            return None
        _beat(p, one["key"])
        n = (e.get("n") or 0) + 1
        got["lists"][one["key"]] = {**e, "at": None, "cut": one["cut"], "new": True, "n": n}
        waitlist.write(p, got)
    return e, {"at": time.time(), "why": one["why"], "n": n, "session": e.get("session"), "said": e.get("said")}


def refused(p, k: str) -> bool:
    """The `q run` that was started is over: did it end before it could say how the list stands? Not when a person's own was
    faster."""
    e = waitlist.lists(p).get(k, {})
    return bool(e.get("new")) and not runner(Path(e["root"]))
