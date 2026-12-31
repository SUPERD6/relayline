"""What another tool did in this folder since a conversation's last turn (#1829), said when the person comes back to it
and writes: who went on, which files it changed, whether it may still be at work. Experimental: made-up session files only.

`ccx/takeover.py` tells a *new* conversation of work that stopped midway. An *old* one has its own context, which does
not hold what another tool changed meanwhile; this tells it, once for each session of another tool, and once more when
the person was away for AWAY_S and that session worked again. It says it from the per-turn hook of Claude Code and
Codex (`ccx turn`: also a window that was never closed) and from Antigravity's start hook, for a conversation it has seen
before (whether that hook fires for one is not known).

The readers are takeover's own. "Last turn": the last thing the tool wrote in this conversation's file before what the
person typed now, by the time in the record, since reopening a conversation touches its file. No model, no network, no
git; at most STEP_S seconds, and what a check did not finish is looked at again at the next turn, then said.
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
    how: str = ""               # of its newest session: "working" | "open" | "stopped" | "" (finished)
    note: str = ""              # a handoff it left, or what it said to one it was given
    seen: dict = field(default_factory=dict)        # session -> when it last worked


@dataclass
class Told:
    """`text` for the hook ('' = nothing), the `tools` it is about, and `mark`, to be run once it is saved output."""
    text: str = ""
    tools: frozenset = frozenset()
    mark: object = None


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
    """When the tool last did or said something in this conversation; None: not seen."""
    for one, at in _backwards(rd, f, f.stat().st_size, (tk.GLANCE, *READ), deadline):
        if one and at and not one["begun"] and (one["turn"] or one["work"]):
            return at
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


def _of_tool(name: str, rd: tk.Reader, folders: list[Path], since: float, told: dict, away: bool, deadline: float) -> Work:
    w, top = Work(name), folders[-1]
    up = {os.path.normcase(x) for x in tk.above(folders)}
    for i, (f, sid, mtime, size, opened) in enumerate(rd.find(folders, deadline, frozenset(), tk.above(folders), since=since)):
        if i >= LOOK:
            w.more = True
            break
        tk.check(deadline)
        key, f = f"{name}|{sid or Path(f).name}", Path(f)
        try:
            got = _since(rd, f, int(size), since, Path(os.path.realpath(opened)), top, deadline)
            if os.path.normcase(opened) in up and not got["files"]:
                continue                                # opened further up: only what it changed says that it was here
            before = told.get(key)
            if not got["at"] or isinstance(before, (int, float)) and (got["at"] <= before or not away):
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
    return w


def _handoffs(me: str, folders: list[Path], since: float, say) -> dict[str, tuple[float, str]]:
    """{tool: (when, what to say)}: it left a handoff to `me` that is not shown yet, or took (or could not take) one of
    `me`'s. Read only: a handoff stays unread until a start shows it."""
    from . import handoff_receipt_store as store, project
    out: dict[str, tuple[float, str]] = {}
    for root in dict.fromkeys((*folders, tk.main_tree(folders[-1]))):
        try:
            if max((x.stat().st_mtime for x in (root / ".ccx" / "handoffs", root / ".ccx" / store.STORE_NAME) if x.exists()),
                   default=0) < since:
                continue                                # neither was written since: nothing to open, on most turns
            for x in (store.load(root, strict=False).get("items") or {}).values():
                at = _time(x.get("updated_at")) or 0
                if x.get("from") == me and x.get("state") in ("accepted", "blocked") and at > since:
                    why = tk.quoted(str(x.get("step") or x.get("reason") or ""))
                    out[x["to"]] = max(out.get(x["to"], (0, "")), (at, say(
                        f"went_on_{x['state']}", file=tk.quoted(str(x.get("file") or "?")), why=f" ({why})" if why else "")))
            todo = project.pending_handoffs(root, me)
            for tool in {h[1].group(1) for h in todo} - {me}:
                h = project.work_in([x for x in todo if x[1].group(1) == tool], me)
                if h and (at := _time(h[1].group(3)) or 0) > since:         # the one to read comes before an old answer
                    out[tool] = (at, say("went_on_handoff", file=h[0].relative_to(root).as_posix()))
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


def _keep(p, who: str, seen: dict, owed: float | None) -> None:
    """Remember what this conversation was told, or since when a check is owed to it. Never raises."""
    try:
        with tk.locked(p):
            now = time.time()
            d = {k: v for k, v in _load(p).items() if isinstance(v, dict) and isinstance(v.get("at"), (int, float))
                 and now - v["at"] < KEEP_DAYS * 86400}
            told = (d.get(who) or {}).get("told")
            d[who] = {"at": now, "told": {**(told if isinstance(told, dict) else {}), **seen},
                      **({"owed": owed} if owed else {})}
            tk.atomic_json(_state(p), dict(sorted(d.items(), key=lambda kv: kv[1]["at"])[-KEEP:]), time.monotonic(), cache=True)
    except Exception as e:  # noqa: BLE001 — never break a turn
        hooktimeout.note(e, "went on: seen")


def _files(w: Work, say) -> str:
    if not w.files:
        return say("went_on_ran") if w.ran else ""
    n = len(w.files) - FILES
    names = ", ".join(tk.quoted(x) for x in w.files[:FILES])
    return say("went_on_changed", files=names + (f" +{n}" if n > 0 else ""), more=say("went_on_more") if w.more else "")


def look(me: str, data: dict, p, *, handoffs: bool = True) -> Told:
    """For conversation `data["session_id"]` of `me`, whose file is `data["transcript_path"]`. Never raises (but for the
    hook's own limit)."""
    try:
        sid, path = str(data.get("session_id") or ""), data.get("transcript_path")
        if not sid or not isinstance(path, str) or not path or not tk.receives(me) \
                or os.environ.get("CCX_ROLE") == "subagent" or not tk.on(p):
            return Told()
        folders = tk.scope(Path(data.get("cwd") or os.getcwd()))
        rd = dict(tk.readers(me, own=True)).get(me)
        if not folders or not rd or not rd.state or not Path(path).is_file() or not tk.writable(p):
            return Told()
        return _look(me, f"{me}:{sid}", rd, Path(path), folders, p, handoffs)
    except (hookbudget.Exhausted, hookbudget.Late):
        raise
    except Exception as e:  # noqa: BLE001 — a hook must never break the turn
        hooktimeout.note(e, "went on")
        return Told()


def _look(me: str, who: str, mine: tk.Reader, f: Path, folders: list[Path], p, handoffs: bool) -> Told:
    from . import transcript  # noqa: F401 — imported before the clock starts
    from .lang import current, say as said
    lang, now = current(p), time.time()

    def say(key, **kw):
        return said(key, p, lang=lang, **kw)
    others = [(n, r) for n, r in tk.readers(me) if r.state and not any(os.environ.get(k) for k in r.parent_env)]
    was = _load(p).get(who)
    was = was if isinstance(was, dict) else {}
    told = was["told"] if isinstance(was.get("told"), dict) else {}
    owed = was["owed"] if isinstance(was.get("owed"), (int, float)) else None
    deadline, last, found = time.monotonic() + STEP_S, None, []
    try:
        last = last_turn(mine, f, deadline)
        if last is None:                                # nothing was said in it yet: a new conversation
            return Told()
        since = max(min(last, owed or last), now - BACK_S)
        for name, rd in others:
            try:
                w = _of_tool(name, rd, folders, since, told, now - since >= AWAY_S, deadline)
            except (tk.Late, hookbudget.Exhausted, hookbudget.Late):
                raise
            except Exception as e:  # noqa: BLE001 — one tool's reader must not hide another's work
                hooktimeout.note(e, f"went on: find {name}")
                continue
            if w.seen:
                found.append(w)
    except tk.Late:
        if not owed or not last:                        # the next turn looks again, from the same moment on
            return Told(mark=(lambda: _keep(p, who, {}, last)) if last else None)
        return Told(say("hint_went_on_late", tools=", ".join(n for n, _ in others)), mark=lambda: _keep(p, who, {}, None))
    notes = _handoffs(me, folders, since, say) if handoffs else {}
    for tool, (at, note) in sorted(notes.items()):
        w = next((x for x in found if x.tool == tool), None)
        key = f"{tool}|handoff"
        if at <= (told.get(key) or 0):
            continue
        if not w:
            found.append(w := Work(tool, at=at))
        w.note, w.seen[key] = note, at
    if not found:
        return Told(mark=(lambda: _keep(p, who, {}, None)) if owed else None)
    found.sort(key=lambda w: -w.at)
    rows = []
    for w in found:
        cmd = say("went_on_read", cmd=f"ccx handoff --from-transcript {w.tool} --session {w.sid} --to {me} --print") \
            if tk.SESSION_ID.fullmatch(w.sid) else ""
        rows.append(say("went_on_row", tool=w.tool, ago=tk.ago(now - w.at, lang),
                        ask=say("went_on_ask", ask=tk.quoted(w.ask)) if w.ask else "", did=_files(w, say),
                        how=say(f"went_on_{w.how}") if w.how else "", note=w.note, cmd=cmd))
    text = say("hint_went_on", ago=tk.ago(now - since, lang), rows="\n".join(rows),
               ask=say("went_on_ask_first") if any(w.how in ("working", "open") for w in found) else "")
    seen = {k: v for w in found for k, v in w.seen.items()}
    return Told(text, frozenset(w.tool for w in found), lambda: _keep(p, who, seen, None))
