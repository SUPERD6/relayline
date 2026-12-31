"""What another tool did in this folder since the person last wrote in a conversation (#1829), said when they come back to it
and write: who went on, which files it changed, whether it may still be at work. Experimental: made-up session files only.

`ccx/takeover.py` tells a *new* conversation of work that stopped midway. An *old* one has its own context, which does
not hold what another tool changed meanwhile; this tells it, once for each session of another tool, and once more when
the person was away for AWAY_S and that session worked again. It says it from the per-turn hook of Claude Code and
Codex (`ccx turn`: also a window that was never closed) and from Antigravity's start hook, for a conversation it has seen
before (whether that hook fires for one is not known).

Since when: the last message of the person that was checked here, kept in <state>/went-on.json, so that nothing the tool did
by itself meanwhile (a task in the background that ended, a long turn) hides another tool's work. Where none is kept (the first
time, and always from a start hook): the last thing the tool itself wrote in the conversation's file, by the time in the
record. That moment moves on only when a check was finished, or was said not to be: what a hook out of time did not see is
looked at again at the next message. The readers are takeover's own. No model, no network, no git; at most STEP_S seconds.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import hookbudget, hooktimeout, takeover as tk

AWAY_S = 30 * 60            # told of a session once; again only when this conversation was left for as long as this
BACK_S = 30 * 86400         # nothing older is looked for (Codex's reader looks through the days of one month)
STEP_S = 0.5                # its share of the turn hook's 2 s
LOOK = 6                    # sessions of one tool looked at, newest first
READ = (tk.TAIL, 8 * tk.TAIL)       # bytes read from the end of another session: more only when the work began before
FILES = 6                   # files named; the others are counted
KEEP_DAYS, KEEP = 30, 200
LOCK_S = 0.2                # waited for another window that is saving; not saved: said again, never lost


@dataclass
class Work:
    """What one tool did here since then."""
    tool: str
    at: float = 0.0
    ask: str = ""
    sid: str = ""
    files: list = field(default_factory=list)
    ran: bool = False
    more: bool = False          # not all of it was read
    left: float | None = None   # not said again yet (AWAY_S), though it worked on after this moment
    how: str = ""               # of its newest session: "working" | "open" | "stopped" | "" (finished)
    note: str = ""              # a handoff it left, or what it said to one it was given
    seen: dict = field(default_factory=dict)        # session -> when it last worked


@dataclass
class Told:
    """`text` for the hook ('' = nothing); `files`: {tool: the files it names or counts}, for each tool whose work it tells
    of; `mark`: to be run once the text is saved output (at once without one)."""
    text: str = ""
    files: dict = field(default_factory=dict)
    mark: object = lambda: None


def _time(iso) -> float | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _backwards(rd: tk.Reader, f: Path, size: int, lengths, deadline: float):
    """(what the reader makes of one line alone, its time) of the last lines of `f`, last first; reads further back only
    when asked for more. Ends with None when it did not get to the beginning."""
    with open(f, "rb") as fh:
        end = size
        for n in lengths:
            begin, lines = tk.tail(fh, size, n)
            if end < size:
                lines = tk.lines_between(fh, begin, end, whole_first=True)
            for line in reversed(lines):
                tk.check(deadline)
                one = rd.state([line])
                yield one, _time(one["at"])
            end = begin
            if not begin:
                return
    yield None, None


def last_turn(rd: tk.Reader, f: Path, deadline: float) -> float | None:
    """When the tool last did or said something in this conversation; None: nothing was said in it yet. When that is
    further back than what is read, or time runs out: the oldest moment that was read."""
    oldest = None
    try:
        for one, at in _backwards(rd, f, f.stat().st_size, (tk.GLANCE, *READ), deadline):
            if one is None:
                return oldest
            if at and not one["begun"] and (one["turn"] or one["work"]):
                return at
            if at:
                oldest = min(at, oldest or at)
    except tk.Late:
        return oldest
    return None


def _since(rd: tk.Reader, f: Path, size: int, since: float, opened: Path, top: Path, deadline: float) -> dict:
    """{"at", "files", "ran", "ask", "more"}: what was done in this session after `since`, in the workspace `top`."""
    out = {"at": 0.0, "files": [], "ran": False, "ask": "", "more": False}
    folder = lru_cache(None)(tk.folder_of)              # the same few paths over and over; each asks the disk
    for one, at in _backwards(rd, f, size, READ, deadline):
        if one is None:
            out["more"] = True
        elif at and at <= since:
            break
        elif one["begun"]:
            out["ask"] = out["ask"] or one["ask"]
        elif one["work"] or one["files"]:
            base = folder(one["cwd"] or ".", str(opened)) or opened
            here = [x for x in (folder(x, str(base)) for x in one["files"]) if x and tk.within(x, top)]
            if one["files"] and not here:
                continue                                # it changed something somewhere else
            out["at"] = max(out["at"], at or 0.0)
            out["ran"] |= not here
            out["files"] += [x for x in (h.relative_to(top).as_posix() for h in reversed(here)) if x not in out["files"]]
    return out


def _of_tool(w: Work, rd: tk.Reader, folders: list[Path], since: float, reach: float, told: dict, away: bool,
             deadline: float) -> None:
    """Fill in `w`. `reach`: files written after this are opened; before `since` only for what was not said yet of a
    session told of before."""
    name, top = w.tool, folders[-1]
    up = {os.path.normcase(x) for x in tk.above(folders)}
    for i, (f, sid, mtime, size, opened) in enumerate(rd.find(folders, deadline, frozenset(), tk.above(folders), since=reach)):
        if i >= LOOK:
            w.more = True
            break
        tk.check(deadline)
        key, f = f"{name}|{sid or Path(f).name}", Path(f)
        before = told.get(key)
        before = before if isinstance(before, (int, float)) else None
        try:
            got = _since(rd, f, int(size), since if before is None else before, Path(os.path.realpath(opened)), top, deadline)
            if not got["at"] or os.path.normcase(opened) in up and not got["files"]:
                continue                                # opened further up: only what it changed says that it was here
            if before is not None and not away:
                w.left = min(before, w.left or before)
                continue
            if got["at"] > w.at:
                st = rd.read(f, int(size), deadline)
                quiet = time.time() - mtime
                w.how = {"open": "working" if quiet < tk.OWN_QUIET_S else "open", "asking": "open"}.get(
                    st["turn"], "stopped" if st["turn"] == "stopped" else "")
                w.at, w.sid, w.ask = got["at"], str(sid or ""), got["ask"] or st["ask"]
        except (tk.Late, hookbudget.Exhausted, hookbudget.Late):
            raise
        except Exception as e:  # noqa: BLE001 — one damaged file must not hide the others
            hooktimeout.note(e, f"went on: {name}")
            continue
        w.seen[key] = got["at"]
        w.files += [x for x in got["files"] if x not in w.files]
        w.ran, w.more = w.ran or got["ran"], w.more or got["more"]


def _handoffs(me: str, folders: list[Path], since: float, say) -> dict[str, tuple[float, str]]:
    """{tool: (when, what to say)}: it left a handoff to `me` that is not shown yet, or took (or could not take) one of
    `me`'s. Their times are whole seconds. Read only: a handoff stays unread until a start shows it."""
    from . import handoff_receipt_store as store, project
    out: dict[str, tuple[float, str]] = {}
    for root in dict.fromkeys((*folders, tk.main_tree(folders[-1]))):
        try:
            if max((x.stat().st_mtime for x in (root / ".ccx" / "handoffs", root / ".ccx" / store.STORE_NAME) if x.exists()),
                   default=0) < since:
                continue                                # neither was written since: nothing to open, on most turns
            for x in (store.load(root, strict=False).get("items") or {}).values():
                at = _time(x.get("updated_at")) or 0
                if x.get("from") == me and x.get("state") in ("accepted", "blocked") and at >= int(since):
                    why = tk.quoted(str(x.get("step") or x.get("reason") or ""))
                    out[x["to"]] = max(out.get(x["to"], (0, "")), (at, say(
                        f"went_on_{x['state']}", file=tk.quoted(str(x.get("file") or "?")), why=f" ({why})" if why else "")))
            todo = project.pending_handoffs(root, me)
            for tool in {h[1].group(1) for h in todo} - {me}:
                h = project.work_in([x for x in todo if x[1].group(1) == tool], me)
                if h and (at := _time(h[1].group(3)) or 0) >= int(since):   # the one to read comes before an old answer
                    out[tool] = (at, say("went_on_handoff", file=_name(
                        (h[0].relative_to(folders[0]) if h[0].is_relative_to(folders[0]) else h[0]).as_posix())))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            hooktimeout.note(e, "went on: handoffs")
    return out


def _state(p) -> Path:
    return p.state / "went-on.json"


def _load(p) -> dict:
    try:
        d = json.loads(_state(p).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(p, who: str, checked: float, late: bool, seen: dict | None = None, left: float | None = None) -> None:
    """Remember what this conversation was told, and up to when it was checked (`late`: a check from there on is not
    finished). Never raises."""
    try:
        with tk.locked(p, LOCK_S):
            now = time.time()
            d = {k: v for k, v in _load(p).items() if isinstance(v, dict) and isinstance(v.get("at"), (int, float))
                 and now - v["at"] < KEEP_DAYS * 86400}
            told = (d.get(who) or {}).get("told")
            told = {k: v for k, v in (told if isinstance(told, dict) else {}).items()
                    if isinstance(v, (int, float)) and now - v < KEEP_DAYS * 86400}
            d[who] = {"at": now, "checked": checked, "told": {**told, **(seen or {})}, **({"late": 1} if late else {}),
                      **({"left": left} if left else {})}
            tk.atomic_json(_state(p), dict(sorted(d.items(), key=lambda kv: kv[1]["at"])[-KEEP:]), time.monotonic(), cache=True)
    except Exception as e:  # noqa: BLE001 — never break a turn
        hooktimeout.note(e, "went on: seen")


def _name(path: str) -> str:
    """A file's name as it is (it is there to be opened): on one line, secrets masked."""
    from .transcript import redact_words
    return redact_words(" ".join(path.splitlines())).replace("`", "'")


def _files(w: Work, say) -> str:
    more = say("went_on_more") if w.more else ""
    if not w.files:
        return say("went_on_ran", more=more) if w.ran else ""
    n = len(w.files) - FILES
    names = ", ".join(_name(x) for x in w.files[:FILES])
    return say("went_on_changed", files=names + (f" +{n}" if n > 0 else ""), more=more)


def look(me: str, data: dict, p, *, handoffs: bool = True, each_turn: bool = True) -> Told:
    """For conversation `data["session_id"]` of `me`, whose file is `data["transcript_path"]`. `each_turn`: this is asked
    at every message of the person. Never raises (but for the hook's own limit)."""
    try:
        sid, path = str(data.get("session_id") or ""), data.get("transcript_path")
        if not sid or not tk.receives(me) or os.environ.get("CCX_ROLE") == "subagent" or not tk.on(p):
            return Told()
        folders = tk.scope(Path(data.get("cwd") or os.getcwd()))
        rd = dict(tk.readers(me, own=True)).get(me)
        if not folders or not rd or not rd.state or not tk.writable(p):
            return Told()
        f = Path(path) if isinstance(path, str) and path and Path(path).is_file() else None
        return _look(me, f"{me}:{sid}", rd, f, folders, p, handoffs, each_turn)
    except (hookbudget.Exhausted, hookbudget.Late):
        raise
    except Exception as e:  # noqa: BLE001 — a hook must never break the turn
        hooktimeout.note(e, "went on")
        return Told()


def _look(me: str, who: str, mine: tk.Reader, f: Path | None, folders: list[Path], p, handoffs: bool, each_turn: bool) -> Told:
    from . import transcript  # noqa: F401 — imported before the clock starts
    from .lang import current, say as said
    lang, now = current(p), time.time()

    def say(key, **kw):
        return said(key, p, lang=lang, **kw)

    def number(key):
        return was[key] if isinstance(was.get(key), (int, float)) else None
    was = _load(p).get(who)
    was = was if isinstance(was, dict) else {}
    told = was["told"] if isinstance(was.get("told"), dict) else {}
    late, deadline = bool(number("late")), time.monotonic() + STEP_S
    since = number("checked") if each_turn or late else None
    if since is None:
        since = last_turn(mine, f, deadline) if f else None
        if since is None:                               # nothing was said in it yet: a new conversation
            return Told(mark=lambda: _keep(p, who, now, False))
        _keep(p, who, since, True)                      # known before the look: the hook's own limit may end it
    since = max(min(since, now), now - BACK_S)
    away, reach = now - since >= AWAY_S, max(min(since, number("left") or since), now - BACK_S)
    others = [(n, r) for n, r in tk.readers(me) if r.state and not any(os.environ.get(k) for k in r.parent_env)]
    found, left, cut = [], [], False
    for name, rd in others:
        w = Work(name)
        try:
            _of_tool(w, rd, folders, since, reach, told, away, deadline)
        except tk.Late:
            cut = True
        except (hookbudget.Exhausted, hookbudget.Late):
            raise
        except Exception as e:  # noqa: BLE001 — one tool's reader must not hide another's work
            hooktimeout.note(e, f"went on: find {name}")
        found += [w] if w.seen else []
        left += [w.left] if w.left else []
    work = list(found)
    for tool, (at, note) in sorted((_handoffs(me, folders, since, say) if handoffs else {}).items()):
        w = next((x for x in found if x.tool == tool), None)
        key = f"{tool}|handoff"
        if at <= (told.get(key) or 0):
            continue
        if not w:
            found.append(w := Work(tool, at=at))
        w.note, w.seen[key] = note, at
    texts = [_text(me, found, now, since, lang, say)] if found else []
    if cut and late:                                    # the second time: say so, and leave it at that
        texts.append(say("hint_went_on_late", tools=", ".join(n for n, _ in others)))
    top = os.path.realpath(folders[-1])
    seen, owed = {k: v for w in found for k, v in w.seen.items()}, cut and not late
    return Told("\n".join(texts), {w.tool: {os.path.normcase(os.path.join(top, x)) for x in w.files} for w in work},
                lambda: _keep(p, who, since if owed else now, owed, seen, min(left, default=None)))


def _text(me: str, found: list[Work], now: float, since: float, lang: str, say) -> str:
    found.sort(key=lambda w: -w.at)
    rows = []
    for w in found:
        cmd = say("went_on_read", cmd=f"ccx handoff --from-transcript {w.tool} --session {w.sid} --to {me} --print") \
            if tk.SESSION_ID.fullmatch(w.sid) else ""
        rows.append(say("went_on_row", tool=w.tool, ago=tk.ago(now - w.at, lang),
                        ask=say("went_on_ask", ask=tk.quoted(w.ask)) if w.ask else "", did=_files(w, say),
                        how=say(f"went_on_{w.how}") if w.how else "", note=w.note, cmd=cmd))
    return say("hint_went_on", ago=tk.ago(now - since, lang), rows="\n".join(rows),
               tell=say("went_on_tell" if any(w.files or w.how or w.note for w in found) else "went_on_tell_if"),
               ask=say("went_on_ask_first") if any(w.how in ("working", "open") for w in found) else "")
