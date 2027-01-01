"""Session start: another tool's session in this folder stopped mid-task (#1201), or this tool's own earlier
conversation there (#1693). Experimental: Claude Code's format was compared with real usage-limit stops
(#1790), Codex's with a real one (agents/takeover_codex.py), Antigravity's only with how a real log writes a tool's
arguments (2026-12-23), the rest of it with source code and synthetic files.

Two layers. This module is the one shared flow: what counts as stopped mid-task (`verdict`), how old is too old,
showing a stop once (`commit`), what the new lead is told (`notice`), and when to say nothing at all (`start_line`).
Each tool brings only its own `Reader` (named by `takeover` in its adapter, `ccx/agents/<name>.py`): where its
sessions for a folder are, where the last turn of one stands, and which variables show it started this process. A
tool whose adapter names no reader is skipped quietly. Adding a tool = adding its reader; nothing here changes.
Readers today: `ccx/agents/takeover_claude.py`, `ccx/agents/takeover_codex.py`, `ccx/agents/agy_transcript.py`.

`ccx mem delta --as <tool>` (the session-start hook) calls `start_line`. When a main session of another
tool here has a last turn that changed files or ran commands and then either ended on a usage limit or an error, or
has no finish mark at all (or ended with words while something it had started ran on), the new lead gets a short
notice once, with the read-only command that assembles the handoff (`ccx handoff --from-transcript ... --print`). No finish mark is never taken as "stopped": the
old session may still be running (waiting on a long command, a sub-agent or an approval), so that notice says to
read only and ask first.

What counts as here: a session opened in this folder, or one opened in a folder further up whose unfinished turn
last worked in this one (or changed files in it), by where it worked, never by what was said (#1790).

Rather no notice than a wrong one: a finished turn, a turn the person stopped themselves, a turn waiting on the
person's answer, a turn that only read or answered, a stop older than MAX_AGE_S, or anything that cannot be read says
nothing. A stop that may be the person's or a closed window's (Codex writes both the same way) is offered as "ask
first". The exception is time (#1741): a check that did not finish says so in one line (`late_line`). No model,
no network, no git; at most STEP_S seconds; one search back in a file reads at most SCAN bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import handoff_files, hookbudget, hooktimeout
from .jsonfile import atomic_json
from .logfile import text_or_none
from .safely import dict_in

TAIL = 256 * 1024           # bytes parsed from the end of a session file
GLANCE = 16 * 1024          # bytes of it parsed first: most sessions end finished, and that is all there is to know
STEPS_BACK = 8              # tails read one before the other while they hold only requests that did no work
SCAN = 16 << 20             # bytes searched further back, only when the tail does not show where the turn began
CHUNK = 1 << 20
WINDOW = 64 * 1024          # bytes parsed around a mark found further back
MAX_AGE_S = 72 * 3600       # a stop older than this is not mentioned (a weekend in between still counts)
OWN_QUIET_S = 120                   # #1693: the same tool's own unfinished turn counts once quiet this long
OLDER_QUIET_S = 30 * 60     # an unfinished turn with no stop mark, not in the newest session: counts once this quiet
LOOK = 12                   # sessions here of one tool judged at most, newest first
SHOW = 2                    # stops shown at one start at most: the person picks
TOGETHER_S = 10 * 60        # stops with no longer gap between them are one event (the limit hits every window at once)
LIST_S = 10.0               # `ccx handoff --unfinished`: a person waits for it, so it looks at everything
STEP_S = 1.0                # this step's own share of the session-start time limit (#1741: 0.03 s idle on a Windows
                            # desktop, up to 0.32 s with every core busy, so 0.5 s left too little margin)
SEEN_DAYS = 14
SEEN_MAX = 200
NOT_NEW = ("resume", "compact")     # hook sources that continue a conversation: no notice, nothing marked
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,79}")
_QUOTA_WORDS = re.compile(r"usage limit|limit reached|hit your (?:\S+ )?limit|spend limit|quota", re.I)
_pending: list[dict] = []           # the stops in the notice computed last, marked as shown by commit()


@dataclass(frozen=True)
class Reader:
    """What one tool tells the shared flow. Both functions may raise: a reader that fails is noted and skipped.

    find(folders, deadline, skip, above) -> iterator of (file, session id, mtime, size, opened), newest first: the
        tool's *main* sessions (not one ccx or another program started, told by a mark in the file, never by how
        its first message reads) that were opened in one of `folders` or `above`, written in the last MAX_AGE_S
        (`recent_files` filters that). `above` are the folders further up: such a session counts only when its
        unfinished turn worked on this workspace (`projects`; the flow checks). `opened`: the folder it was opened
        in, as `folders` / `above` give it. `skip`: session ids to pass over (#1693: the conversation now starting,
        when the tool's own earlier ones are asked for). A generator, so that nothing is read past what the flow
        looks at. Call `check(deadline)` in loops. With `every=True` (`ccx handoff --unfinished`): no limit on how
        many files are looked at. `since`: only sessions written after this time, instead of the last MAX_AGE_S
        (ccx/went_on.py), however many; no other file is opened.
    read(file, size, deadline) -> dict: where its last turn stands, a `blank()` filled in:
        turn   None (not seen) | "open" (begun, no finish mark) | "asking" (waiting on the person's answer) |
               "done" | "interrupted" (the person stopped it, for sure; a tool that writes a closed window the same
               way says "open" with why "cut") | "stopped" (ended on a usage limit or an error)
        work   the turn changed files or ran commands (reading alone is not work)
        files  what it changed, as the tool wrote it (absolute, or from `cwd`);  cwd  the folder it last worked in
        why    "quota" | "error" when stopped, "cut" (see interrupted), "left" (see going)
        going  what it started that was not seen to end (`started`, `over`): a command in the background, a sub-agent, a
               timer. When that ends the tool, if still open, wakes the model, which goes on. So a turn that was "done" is given as
               "open" with why "left" while something it started itself is among these (`last_turn`)
        left   True: it "stopped" while something it started itself is among these: the notice says that too
        ask    the person's last request (raw: the flow redacts it)
        marks  turn boundaries were seen at all (False = the format was not understood: no notice)
        key    what identifies this turn, so the same stop is shown once and a later one again
        at     the ISO time of the last record read ("" = the file's mtime is used)
        Start each turn with `begin` and read through `last_turn`: a request after an unfinished turn that did no
        work of its own (the limit hit again at once) does not hide that turn.
        `tail`, `rfind_back`, `whole_lines` read a file's end and search back within TAIL + SCAN.
        `check` raises `Late` past the deadline: let it (and hookbudget.Exhausted) through, never catch it with a
        broad `except Exception`. `full` and `final` in `blank()` are free for a reader's own use.
    parent_env: variables set when this tool started the current process (its own session is then busy waiting
        on this one, not stopped): that tool is skipped.
    state(lines) -> dict: `read`'s answer from these lines alone, for ccx/whereabouts.py, which reads a file whole.
        It notes with `did` what the turn did and where. Without it `ccx run --carry-on` refuses the tool.
    settle(file, st, deadline): calls `over` for what `going` holds and another file shows to have ended (optional)."""
    find: Callable
    read: Callable
    parent_env: tuple = ()
    state: Callable | None = None
    settle: Callable | None = None


class _Late(Exception):
    """This step ran past STEP_S: stop reading and say so in one line (`late_line`, #1741)."""


Late = _Late                        # the name readers see


def on(p) -> bool:
    """`hooks.takeover` (default true); false switches the notice off."""
    from .config import load_config
    return (load_config(p).get("hooks") or {}).get("takeover", True) is not False


def check(deadline: float) -> None:
    hookbudget.check()
    if time.monotonic() > deadline:
        raise _Late()


def readers(me: str, own: bool = False) -> list[tuple[str, Reader]]:
    """(name, reader) of every other tool whose adapter names a reader (with `own`, `me` too: #1693); none named =
    not taken over, no error. A reader that cannot be loaded is noted and left out; the others still count."""
    import importlib
    from . import agents
    out = []
    for name in sorted(agents.NAMES, key=lambda n: n == me):       # its own last
        if name == me and not own:
            continue
        try:
            ref = getattr(agents.get(name), "takeover", None)
            if not ref:
                continue
            mod, attr = ref.split(":")
            rd = getattr(importlib.import_module(mod), attr)
            if not isinstance(rd, Reader):
                raise TypeError(f"{ref} is not a takeover.Reader")
        except Exception as e:  # noqa: BLE001 — one tool's broken entry must not hide another's stop
            hooktimeout.note(e, f"takeover reader {name}")
            continue
        out.append((name, rd))
    return out


def known(name) -> bool:
    """A tool ccx has an adapter for (a stored "from" names one)."""
    from . import agents
    return name in agents.NAMES


def receives(me) -> bool:
    """Can `me` get the notice: a lead with a session-start hook (`--as` of a tool without one is a person's
    manual run; nothing is shown or marked)."""
    from . import agents
    return bool(me) and (me in agents.leads() and bool(agents.get(me).start_hook) or me in agents.start_notices())


# ------------------------------------------------------------------ helpers for readers
def subdirs(d: Path) -> list[Path]:
    try:
        with os.scandir(d) as it:
            return [Path(e.path) for e in it if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def jsonl_entries(d: Path) -> list:
    try:
        with os.scandir(d) as it:
            return [e for e in it if e.name.endswith(".jsonl")]
    except OSError:
        return []


def recent_files(entries, prefix: str, now: float, since: float | None = None) -> list[tuple[float, int, Path]]:
    """(mtime, size, path) of the regular files among these scandir entries whose name starts with `prefix`,
    written in the last MAX_AGE_S (or after `since`), newest first."""
    out = []
    for e in entries:
        if not e.name.startswith(prefix):
            continue
        try:
            if not e.is_file(follow_symlinks=False):
                continue
            # free on Windows: scandir already has it, but maybe not the latest of a file its program holds open
            st = e.stat() if since is None else os.stat(e.path)
        except OSError:
            continue
        if st.st_mtime >= (now - MAX_AGE_S if since is None else since):
            out.append((st.st_mtime, st.st_size, Path(e.path)))
    return sorted(out, key=lambda x: x[0], reverse=True)


def parse_line(line):
    from .config import loads_deep_safe
    try:
        return loads_deep_safe(line)
    except (ValueError, RecursionError):
        return None


def split_lines(text: str) -> list[str]:
    """JSON lines split on "\n" only: str.splitlines also splits on U+2028, form feeds and the like, which JSON
    strings may hold raw, and would cut one record in two."""
    return [x for x in text.split("\n") if x.strip()]


def tail(fh, size: int, length: int = TAIL) -> tuple[int, list[str]]:
    """(where the whole lines of the file's last `length` bytes begin, those lines). The line cut by the tail's start
    is left to a search further back."""
    start = max(0, size - length)
    fh.seek(start)
    data = fh.read(size - start)
    if start:
        nl = data.find(b"\n")
        start, data = (start + nl + 1, data[nl + 1:]) if nl >= 0 else (size, b"")
    return start, split_lines(data.decode("utf-8", "replace"))


def lines_between(fh, start: int, end: int, whole_first: bool = False) -> list[str]:
    """The lines between byte offsets; the first is dropped when `start` may cut it."""
    fh.seek(start)
    data = fh.read(max(0, end - start))
    if start and not whole_first:
        nl = data.find(b"\n")
        data = data[nl + 1:] if nl >= 0 else b""
    return split_lines(data.decode("utf-8", "replace"))


def whole_lines(fh, at: int = 0, end: int = SCAN, deadline: float = float("inf")):
    """Whole lines from byte offset `at` (a line's start) on, none past `end`: WINDOW bytes of them, not counting a
    line longer than that (a request with a picture in it is one line of any size). Read as they are asked for."""
    fh.seek(at)
    used = 0
    while at < end and used < WINDOW:
        check(deadline)
        line = fh.readline(end - at)
        if not line:
            return
        at += len(line)
        used += len(line) if len(line) <= WINDOW else 0
        yield line.decode("utf-8", "replace")


def rfind_back(fh, end: int, deadline: float, needles: tuple[bytes, ...], wanted=None, floor: int = 0) -> int | None:
    """The start of the last line before `end` (at most SCAN back, not before `floor`) holding one of the needles
    and, when `wanted` is given, for which wanted(line) is true."""
    lo = max(floor, end - SCAN)
    pos, carry = end, b""
    while pos > lo:
        check(deadline)
        start = max(lo, pos - CHUNK)
        fh.seek(start)
        buf = fh.read(pos - start) + carry
        lines = buf.split(b"\n")
        whole = start == floor                          # a line begins here; anywhere else the first piece is cut
        carry = b"" if whole else lines[0]
        body = lines if whole else lines[1:]
        at = start + len(buf)                           # end of the line looked at; walks back line by line
        for line in reversed(body):
            line_start = at - len(line)
            if any(n in line for n in needles) and (wanted is None or wanted(line)):
                return line_start
            at = line_start - 1
        pos = start
    return None


def find_on(fh, start: int, end: int, needles: tuple[bytes, ...], wanted) -> int | None:
    """The start of the first line between these byte offsets (`start` begins one) holding one of the needles for
    which wanted(line) is true."""
    fh.seek(start)
    at = start
    for line in fh.read(max(0, end - start)).split(b"\n"):
        if any(n in line for n in needles) and wanted(line):
            return at
        at += len(line) + 1
    return None


def blank() -> dict:
    return {"turn": None, "work": False, "ask": "", "why": "", "marks": False, "key": "", "at": "", "full": False,
            "final": None, "files": [], "dirs": [], "said": [], "ran": [], "past": [], "cwd": "", "base": "",
            "gap": False, "begun": False, "before": None, "unseen": True,
            "going": {}, "left": False, "reads": None}     # reads: True: the last turn could change no file; None: not told


_LEFT = ("ask", "key", "why", "files", "dirs", "said", "ran", "cwd", "base",
         "gap")     # kept of an unfinished turn when the next begins


def begin(st: dict, **turn) -> None:
    """A new turn (`begun`: its beginning was read). The one before it, when it did work and has no finish, is kept in
    `before` (a turn without work passes on what it was given); `unseen`: whether there is one is not known, since
    the file was read only from the middle of that turn on."""
    left, unseen = None, False
    if st["turn"] in (None, "open", "stopped", "asking"):
        if not st["begun"]:
            unseen = True
        elif st["work"]:
            left = {k: st[k] for k in _LEFT}
        else:
            left, unseen = st["before"], st["unseen"]
    # for ccx/whereabouts.py: what was done since the last turn that was finished
    past = [] if st["turn"] == "done" else [*st["past"], {k: st[k] for k in ("files", "dirs", "ran", "base", "gap")}]
    if st["turn"] in ("done", "interrupted"):           # else that one is what is left to do, with what it started
        for x in st["going"].values():
            x["now"] = False
    st.update(turn="open", work=False, past=past, ask="", why="", files=[], dirs=[], said=[], ran=[], gap=False,
              begun=True, before=left, unseen=unseen)
    st.update(turn)


def settled(st: dict) -> bool:
    """The last turn is over, whatever came before: nothing further back can change that."""
    return st["marks"] and st["turn"] in ("done", "interrupted", "asking")


def looks_back(st: dict) -> bool:
    """The last turn stopped before it did any work, and whether an unfinished one is before it is not known."""
    return st["turn"] in ("open", "stopped") and not st["work"] and not st["before"] and st["unseen"]


def started(st: dict, key: str, kind: str, wakes: bool = True, **more) -> None:
    """Note something that runs on by itself: `kind` "command" | "agent" | "timer"; `wakes`: when it ends the model is
    told and goes on, with nobody asking. `now`: started (or woken again) since the last turn that was finished."""
    st["going"][key] = {"kind": kind, "wakes": wakes, "now": True, **more}


def over(st: dict, key: str) -> None:
    st["going"].pop(key, None)


def woken(st: dict) -> None:
    """The model was told that something ended, so it goes on: the turn that had ended, however, is not over."""
    if st["turn"] in ("done", "stopped", "interrupted"):
        st.update(turn="open", why="")


def wakes(st: dict) -> bool:
    """The last turn ended, with words or on a limit or an error, while something it started runs on that will wake the
    model. (Stopped by the person, it is woken as well; what they stopped is not offered to the next one, only asked
    about by `ccx run --carry-on`.)"""
    return st["turn"] in ("done", "stopped") and any(x["now"] and x["wakes"] for x in st["going"].values())


def read_tail(fh, size: int, deadline: float, state: Callable, asked: tuple[tuple[bytes, ...], Callable],
              work: tuple[tuple[bytes, ...], Callable], over: tuple[str, ...] = ("done",)) -> tuple[dict, int | None]:
    """(where the last turn stands of a file `size` bytes long, where the earliest request it read begins), from the
    last TAIL bytes; when they hold no request and the turn is not `over`, the last request further back (at most
    SCAN), for the quote and the turn's key, and whether the turn did any work between that request and the tail.
    `asked` and `work`: what a line of a request, and of work, holds, and the check that it is one."""
    start, lines = tail(fh, size)
    st = state(lines)
    if st["begun"]:
        return st, find_on(fh, start, size, *asked) if looks_back(st) else None
    if not start or st["turn"] in over and not wakes(st):
        return st, None
    at = rfind_back(fh, start, deadline, *asked)
    if at is None:
        return {**st, "gap": True}, None
    st = state(whole_lines(fh, at, start, deadline))
    gap = fh.tell() < start
    st = {**state(lines, st), "gap": gap or st["gap"]}
    if not st["work"]:
        st["work"] = rfind_back(fh, start, deadline, *work, floor=at) is not None
    return st, at


def last_turn(fh, size: int, deadline: float, state: Callable, read_end: Callable, waits: tuple[bytes, ...] = (),
              settle: Callable | None = None) -> dict:
    """What `Reader.read` returns, for a file of JSON lines. `state(lines)`: a reader's own parsing; `read_end(size)`
    -> (state of the file's last turn, were it `size` bytes long; where the earliest turn begins of those it read,
    needed only when that state `looks_back`). While it does, the file is read again as if it ended there. `waits`: what
    a line holds that says something runs on; a finished turn counts as finished when the last TAIL bytes hold none.
    `settle(st)`: see `Reader`."""
    st = state(tail(fh, size, GLANCE)[1])
    if settled(st) and not (st["turn"] == "done" and _holds(fh, size, waits)):
        return st
    st, at = read_end(size)
    left, seen, end = st["before"], st, size
    for _ in range(STEPS_BACK):
        if not at or not looks_back(seen):
            break
        check(deadline)
        end = at                                        # where that turn stopped: the same however the file grows
        seen, at = read_end(end)
        if seen["turn"] in ("open", "stopped", "asking"):
            left = {k: seen[k] for k in _LEFT} if seen["work"] else seen["before"]
    if left and not st["work"] and st["turn"] in ("open", "stopped"):
        # that one is what is left to do; its key is the same however often it was tried again
        cut = left["why"] == "cut"                      # maybe the person's own stop: a limit hit later changes nothing
        st.update(left, work=True, marks=st["marks"] or seen["marks"], key=left["key"] or f"@{end}",
                  turn="open" if cut else st["turn"], why="cut" if cut else st["why"] or left["why"])
    if st["going"] and settle:
        settle(st)
    if wakes(st):
        st.update({"turn": "open", "why": "left"} if st["turn"] == "done" else {"left": True})
    return st


def _holds(fh, size: int, needles: tuple[bytes, ...]) -> bool:
    fh.seek(max(0, size - TAIL))
    data = fh.read(min(size, TAIL)) if needles else b""
    return any(n in data for n in needles)


def changed(st: dict, names) -> None:
    """Note the files a turn changed (the last 100)."""
    for x in names:
        if isinstance(x, str) and x and x not in st["files"]:
            st["gap"] |= len(st["files"]) > 99
            st["files"] = [*st["files"][-99:], x]


def ran_in(st: dict, folder: str, said: str = "") -> None:
    """Note the folder a command (or a search) of this turn was about; "" when it names none: it ran in
    `st["base"]`, the folder the turn began in (the one the session was opened in when that is ""). After 60 only
    folders not noted yet. `said`: the command, which may name other places too."""
    if said:
        st["said"].append(said)
    if len(st["dirs"]) < 60 or folder not in st["dirs"]:
        st["dirs"].append(folder)


def did(st: dict, start: str, said: str | None, shell: bool = True) -> None:
    """Note something this turn did: the folder it began in ("" as for `ran_in`) and the command; `shell` False: words
    for a sub-agent, which are no command; None: done somewhere that is not said."""
    st["ran"].append((start, said, shell))


def stamp(e: dict, st: dict) -> None:
    t = e.get("timestamp")
    if isinstance(t, str) and t:
        st["at"] = t


_CCX_MARK = re.compile(r"\s*(?:/[\w-]+\s+)?\[ccx sub-task")      # how every prompt ccx sends begins (ccx/prompts.py);
                                    # Antigravity's plan mode puts "/plan" before it


def started_by_ccx(text: str) -> bool:
    """A session's first request is one ccx sent: told by ccx's own mark, never by how the words read (a person's
    first message is often a pasted brief)."""
    return bool(_CCX_MARK.match(text or ""))


def looks_like_quota(text: str) -> bool:
    from .quota_signals import identify
    try:
        if identify(text or "")["kind"] == "quota":
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(_QUOTA_WORDS.search(text or ""))


def digest(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()[:16]


# ------------------------------------------------------------------ the shared rules
def verdict(st: dict) -> str | None:
    """'stopped' (a usage-limit or error stop mark), 'open' (no finish mark: crashed, window closed, or still
    running), or None (finished, stopped by the person, waiting on the person, no work, or not understood)."""
    if not st["marks"] or not st["work"]:
        return None
    return st["turn"] if st["turn"] in ("stopped", "open") else None


def _age(st: dict, mtime: float) -> float:
    try:
        t = datetime.fromisoformat(str(st["at"]).replace("Z", "+00:00")).timestamp() if st["at"] else mtime
    except ValueError:
        t = mtime
    return max(0.0, time.time() - min(t, mtime))


def stopped_at(st: dict | None, f: Path) -> float:
    """When the last thing was written into this session, as it says itself, else when its file was."""
    mtime = f.stat().st_mtime
    return time.time() - _age(st, mtime) if st else mtime


# ------------------------------------------------------------------ shown once
def _seen_file(p) -> Path:
    return p.state / "takeover-seen.json"


def _seen(p) -> dict:
    return dict_in(_seen_file(p))


def commit(p) -> None:
    """Mark the notice computed last as shown, once it is in the hook's output. Never raises."""
    global _pending
    recs, _pending = _pending, []
    if not recs:
        return
    try:
        with _locked(p):
            now = time.time()
            d = {k: v for k, v in _seen(p).items()
                 if isinstance(v, dict) and isinstance(v.get("at"), (int, float)) and now - v["at"] < SEEN_DAYS * 86400}
            for rec in recs:
                d[rec.pop("key")] = {**rec, "at": now}
            d = dict(sorted(d.items(), key=lambda kv: kv[1]["at"])[-SEEN_MAX:])
            atomic_json(_seen_file(p), d, time.monotonic(), cache=True)
    except Exception as e:  # noqa: BLE001 — never break session start
        hooktimeout.note(e, "takeover seen")


@contextmanager
def _locked(p, timeout: float = 1.0):
    """An OS lock around the read-change-write of the seen file (two sessions starting at once); a crash releases
    it. Small on purpose: ccx.ability's lock costs ~0.3 s of imports inside the session-start time limit."""
    p.state.mkdir(parents=True, exist_ok=True)
    with open(p.state / "takeover.lock", "a+b") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("takeover seen file is busy")
                time.sleep(0.02)
        try:
            yield
        finally:
            fh.seek(0)
            if os.name == "nt":
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh, fcntl.LOCK_UN)


def took_over_from(p, agent: str, session: str) -> dict | None:
    """The notice that `agent` session `session` was opened with, if it is in the hub: {"from", "session"}. None when
    it named two stops: which one the person picked is not known."""
    got = [v for v in _seen(p).values()
           if isinstance(v, dict) and v.get("by") == agent and v.get("by_session") == session]
    return {"from": got[0].get("from"), "session": got[0].get("session")} if len(got) == 1 else None


# ------------------------------------------------------------------ the notice
def _hook_input() -> dict:
    """The hook's JSON on stdin ({"source", "session_id", ...}); {} when there is none within a moment."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
    except (ValueError, OSError):                       # a closed stdin: no input, never a failed hook
        return {}
    box: list = []

    def read():
        # os.read, not sys.stdin.buffer.read: a thread left waiting in the buffered reader holds its lock, and
        # interpreter shutdown then dies with "could not acquire lock for <stdin>" (non-zero exit, no hook output)
        got: list = []
        try:
            fd = sys.stdin.fileno()
            while sum(map(len, got)) < (1 << 20):
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                got.append(chunk)
                try:                                    # whole JSON already: a tool that keeps stdin open
                    json.loads(b"".join(got).decode("utf-8-sig"))
                    break
                except ValueError:
                    continue
        except Exception:  # noqa: BLE001
            pass
        finally:
            box.append(b"".join(got))

    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(0.3)
    try:
        d = json.loads(box[0].decode("utf-8-sig", "replace") or "{}") if box else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _ago(seconds: float, lang: str) -> str:
    m = max(1, int(seconds // 60))
    if m < 90:
        return f"{m} 分钟" if lang == "zh" else f"{m} min"
    h = int(seconds // 3600)
    return f"{h} 小时" if lang == "zh" else f"{h} h"


def _quote(text: str) -> str:
    from .transcript import redact_words
    t = " ".join(redact_words(text_or_none(text)).split())      # half a character in it would end the hook's output
    t = t.translate(str.maketrans({'"': "'", "[": "(", "]": ")", "`": "'", "“": "'", "”": "'"}))
    return t if len(t) <= 100 else t[:99] + "…"


def _path(text: str) -> str:
    """A path as it is (never cut: it is where to go), on one line."""
    return " ".join(text.splitlines())


@dataclass(frozen=True)
class _Stop:
    """One unfinished turn that may be offered."""
    tool: str
    file: Path
    sid: str
    mtime: float
    verdict: str
    st: dict
    key: str
    where: tuple                    # names of the projects it worked on, below the folder it was opened in
    above: bool                     # opened further up than this workspace
    away: str                       # opened here, but at work in this folder, outside the one it was opened in
    here: bool                      # it stood in the very folder that is starting now, not in one below it
    second: bool                    # offered only when a place is left (`_of_tool`)
    told: dict | None = None        # who was told of this stop before: a conversation of another tool when `me` made it,
                                    # one of its own tool else (`_taken_over`)
    before: list = field(default_factory=list)      # the stops this one went on with, which its page leads to


def _folder(text, base: str = "") -> Path | None:
    try:
        p = Path(base, text) if base else Path(text)
        return Path(os.path.realpath(p)) if p.is_absolute() else None
    except (OSError, ValueError, TypeError):
        return None


def _within(d: Path, top: Path) -> bool:
    a, b = os.path.normcase(d), os.path.normcase(top)
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _project_of(d: Path, opened: Path) -> Path:
    """The project a folder below `opened` is in: the nearest folder holding `.git`, else the first one below
    `opened` (`opened` itself when it is part of a repository)."""
    x = d
    while not _same(x, opened) and x != x.parent:
        if _repo(x):
            return x
        x = x.parent
    top = (scope(opened) or [opened])[-1]
    if _repo(top) or _same(d, opened):
        return opened
    return Path(opened, d.parts[len(opened.parts)])


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def projects(st: dict, opened: Path) -> list[tuple[Path, Path]]:
    """(folder worked in, its project) for what the unfinished turn worked on below the folder its session was opened
    in: the folder it last worked in (of 160 real stops opened further up, all stood in the project itself or below it,
    #1790); while that is still the folder it was opened in, or one outside it, where the files it changed are. What
    it said does not count."""
    opened = Path(os.path.realpath(opened))
    cwd = _folder(st["cwd"] or ".", str(opened))
    if cwd and _within(cwd, opened) and not _same(cwd, opened):
        dirs = [cwd]
    else:
        files = (_folder(x, str(cwd or opened)) for x in st["files"])
        dirs = [d for d in dict.fromkeys(f.parent for f in files if f) if _within(d, opened)]
    return [(d, _project_of(d, opened)) for d in dirs[-20:]]


def _away(st: dict, opened: Path, deadline: float) -> Path | None:
    """`_elsewhere`; None too when it can't tell (a folder this user may not look into, say): a hint less, never the
    unfinished work itself."""
    try:
        return _elsewhere(st, opened, deadline)
    except (_Late, hookbudget.Exhausted):
        raise
    except Exception as e:  # noqa: BLE001 — see above
        hooktimeout.note(e, "takeover away")
        return None


def _elsewhere(st: dict, opened: Path, deadline: float) -> Path | None:
    """The project outside the folder a session was opened in that its unfinished turn was at: every command it ran,
    file it changed and place it read was there, and no command names this folder (one real session stood in its own
    folder while all it did was `cd` somewhere else and temp files, #1790). Anything here, in another checkout of this
    project or not known to be a folder, or a part of the turn that was not read (`gap`): None. Saying nothing costs a
    hint, a wrong place the work."""
    opened = Path(os.path.realpath(opened))
    if st["gap"] or projects(st, opened) or _named(opened, st["said"]):
        return None
    base = _folder(st["base"] or ".", str(opened)) or opened
    ran = [x or "." for x in st["dirs"]] + [os.path.dirname(x) or "." for x in st["files"]]
    mine, tops = _main_tree((scope(opened) or [opened])[-1]), {}
    for x in dict.fromkeys(ran or [st["cwd"] or "."]):  # where it stood, when that is all there is to go by
        check(deadline)
        d = _folder(x, str(base))
        if not d or _within(d, opened) or _within(opened, d):
            return None
        there, skip = d.is_dir(), _scratch(d, opened)
        if not there and (not skip or x in st["dirs"]):
            return None
        top = (scope(d) or [d])[-1]
        if there and _same(_main_tree(top), mine):      # before `skip`: a worktree may be in the temp folder
            return None
        if not skip:
            tops[x] = top
    at = [tops[x] for x in reversed(ran or list(tops)) if x in tops]
    return max(at, key=at.count) if at else None        # the one most of it was in, the last one of equals


def _named(folder: Path, said: list[str]) -> bool:
    """Whether a command names this folder, or something in it, by its whole path, from the home or beside it."""
    def flat(x: str) -> str:
        x = re.sub(r"[\\/]+", "/", x)
        return re.sub(r"(?<![\w])([a-z]):/", r"/\1/", x.lower()) if os.name == "nt" else x
    names = [flat(str(folder)), flat(f"../{folder.name}")]
    if _within(folder, Path.home().resolve()):
        below = folder.relative_to(Path.home().resolve())
        names += [flat(f"{x}/{below}") for x in ("~", "$HOME", "${HOME}", "$env:USERPROFILE", "%USERPROFILE%")]
    return any(re.search(re.escape(n) + r"(?![\w.-])", flat(x)) for x in said for n in names)


def _scratch(d: Path, opened: Path) -> bool:
    """A folder that says nothing of the project worked on: the temp folder, the home itself, a tool's own in it."""
    import tempfile                                     # here: most starts never need it
    home = Path.home().resolve()
    temps = {tempfile.gettempdir(), *(("/tmp", "/var/tmp") if os.name != "nt" else ())}
    if any(_within(d, t) and not _within(opened, t) for t in (Path(os.path.realpath(x)) for x in temps)):
        return True
    first = d.parts[len(home.parts):][:1] if _within(d, home) else ("",)
    return not first or (first[0].startswith(".") or first[0] == "AppData") and not _within(opened, home / first[0])


def _repo(d: Path) -> bool:
    """Whether `d` is the top of a repository or worktree (no, when this user may not look)."""
    return os.path.exists(d / ".git")


def _main_tree(top: Path) -> Path:
    """The main checkout of a worktree (its `.git` is a file naming `<main>/.git/worktrees/<name>`), else `top`."""
    try:
        if (top / ".git").is_file():
            to = Path(top, (top / ".git").read_text(encoding="utf-8").partition("gitdir:")[2].strip())
            if to.parent.name == "worktrees" and to.parents[1].name == ".git":
                return Path(os.path.realpath(to.parents[2]))
    except (OSError, ValueError):
        pass
    return top


def _worked_here(folders: list[Path], worked: list[tuple[Path, Path]]) -> bool:
    """Was it this workspace? Its own project, or a folder below the one we are in that is no project of its own."""
    start, top = folders[0], folders[-1]
    return any(_same(root, top) or _within(d, start) and _within(start, root) for d, root in worked)


def _names(opened: Path, worked: list[tuple[Path, Path]], stood: str) -> tuple:
    """What to call the (at most two) projects last worked on: a repository by its top, anything else, and the
    folder it `stood` in, by the whole way there from `opened` (the first folder on that way says too little)."""
    opened = Path(os.path.realpath(opened))
    cwd = _folder(stood or ".", str(opened))
    called = (d if cwd and _same(d, cwd) or not _repo(root) else root
              for d, root in reversed(worked) if not _same(root, opened))
    return tuple(dict.fromkeys(str(Path(*x.parts[len(opened.parts):])) for x in called))[:2]


def above(folders: list[Path]) -> list[Path]:
    """The folders further up than this workspace, up to the home folder (or the drive's top outside it): people open
    a tool there and work on a project below."""
    home, out = Path.home().resolve(), []
    for x in folders[-1].parents:
        if x in home.parents:
            break
        out.append(x)
    return out


def _of_tool(name: str, rd: Reader, folders: list[Path], deadline: float, p, skip, own: bool,
             found: list[_Stop], others: list[float], every: bool = False) -> bool:
    """Add this tool's unfinished turns here to `found`, newest first, and the times of its other sessions here to
    `others`. The newest session counts with or without a stop mark; an older one without a mark only once it is
    quiet for OLDER_QUIET_S (another window may still be working), and then only `second`, like one that was at work
    somewhere else (`_away`): they take the places no other needs. A stop is told once to a conversation of the tool
    that stopped, and once to one of the others (#1827). Stops at LOOK sessions, or at SHOW and all that
    stopped together with those (True: there are more, not looked at); `every`: neither, what was shown before
    counts too, and True: one could not be read."""
    up = above(folders)
    at_top = {os.path.normcase(x) for x in up}
    newest, seen, mine, looked, last, lost = True, {} if every else _seen(p), 0, 0, 0.0, False
    for f, sid, mtime, size, opened in rd.find(folders, deadline, skip, up, **({"every": True} if every else {})):
        if not every and (looked >= LOOK or mine >= SHOW and last - mtime > TOGETHER_S):
            return True
        check(deadline)
        f, sid = Path(f), str(sid or "")
        try:
            st = rd.read(f, int(size), deadline)
            v, higher = verdict(st), os.path.normcase(opened) in at_top
            worked = projects(st, opened) if v else []
            names = () if higher else _names(opened, worked, st["cwd"])
            stood = _folder(st["cwd"] or ".", str(opened)) if v else None
            away = _away(st, opened, deadline) if v and not higher else None
        except (_Late, hookbudget.Exhausted):
            raise
        except Exception as e:  # noqa: BLE001 — one damaged file must not hide the others
            hooktimeout.note(e, f"takeover read {name}")
            lost = every
            continue
        if higher and not (v and _worked_here(folders, worked)):
            continue                                    # opened further up, and not (or not known to be) about this
        looked += 1
        quiet = time.time() - mtime
        first, newest = newest, False
        if v is None or _age(st, mtime) > MAX_AGE_S \
                or v == "open" and quiet < max(OWN_QUIET_S if own else 0, 0 if first else OLDER_QUIET_S):
            others.append(mtime)
            continue
        turn = f"{name}|{sid or f.name}|{st['key'] or (size if v == 'stopped' else 'open')}"
        # its own has a mark of its own; a turn told as "open" is said again when it is seen to have stopped
        mine_key, theirs = digest(turn + ("|open" if v == "open" else "|own")), digest(turn)
        key = mine_key if own else theirs
        if key in seen:
            if not away:
                others.append(mtime - TOGETHER_S)       # unfinished too: what stopped together with it did not go on
            continue
        second = bool(away) or v == "open" and not first
        told = seen.get(theirs if own else mine_key)
        if not second and not told:                     # one told before may yet be left out (`_taken_over`)
            mine, last = mine + 1, mtime
        found.append(_Stop(name, f, sid, mtime, v, st, key, names, higher, str(away or ""),
                           bool(stood) and _same(stood, folders[0]), second, told if isinstance(told, dict) else None))
    return lost


def _taken_over(found: list[_Stop], me: str, folders: list[Path], p) -> list[_Stop]:
    """Those told of before to a conversation (of another tool when `me` made the stop, of its own tool else) that need
    not be told again. It was told of this one stop alone (of two, which it went on with is not known), and since then its
    tool has handed over to `me`, or it has itself stopped here: then it is offered, its page names this one, and both are
    marked when it is shown (`before`)."""
    out = []
    for s in found:
        by, at, sid = ((s.told or {}).get(k) for k in ("by", "at", "by_session"))
        if not by or not sid or not isinstance(at, (int, float)) or (took_over_from(p, by, sid) or {}).get("session") != s.sid:
            continue
        on = next((x for x in found if x is not s and x.tool == by and x.sid == sid), None)
        if on and not on.away and not on.second:
            on.before.append(s)
            out.append(s)
        elif _handed_over(by, me, at, folders):
            out.append(s)
    return out


def _handed_over(by: str, me: str, since: float, folders: list[Path]) -> bool:
    """A handoff from `by` to `me` (or to any) that says it was written after `since`. The file's own time says nothing:
    git writes it anew at a checkout."""
    try:
        for root in dict.fromkeys((*folders, _main_tree(folders[-1]))):         # where `project.find_root` may keep them
            for f in (f for to in (me, "any") for f in (root / ".ccx" / "handoffs").glob(f"*-{by}-to-{to}*.md")):
                with open(f, encoding="utf-8", errors="replace") as fh:
                    m = handoff_files._HEAD.match(fh.readline(400))
                    if fh.readline(400).startswith("# Handoff Receipt "):       # says only that it was read
                        continue
                if m and m[1] == by and m[2] in (me, "any") and datetime.fromisoformat(m[3]).timestamp() > since:
                    return True
    except (OSError, ValueError, OverflowError) as e:
        hooktimeout.note(e, "takeover handoffs")        # not known: the stop is told
    return False


def _ranked(found: list[_Stop]) -> list[_Stop]:
    """In the order to offer them: `second` ones last, then newest first; among those that stopped together (no gap
    over TOGETHER_S: which came last says nothing) the ones that stood in this very folder first."""
    out, event, before = [], 0, None
    for s in sorted(found, key=lambda x: (not x.second, x.mtime, x.sid), reverse=True):
        if before and (before.second != s.second or before.mtime - s.mtime > TOGETHER_S):
            event += 1
        out.append((event, not s.here, len(out), s))
        before = s
    return [x[-1] for x in sorted(out, key=lambda x: x[:3])]


def _stops(me: str, folders: list[Path], p, deadline: float, starting: Callable[[], str],
           every: frozenset | None = None) -> tuple[list, list, bool, int | None]:
    """(the unfinished turns to offer, `_ranked`, at most SHOW; the times of the other sessions here;
    whether time ran out before all were looked at, which with nothing found is raised as Late; how many more
    unfinished turns were seen, None when others were not looked at). `every` (session ids to pass over): no limits,
    every tool. Without it, a tool that started this process, or whose reader fails, is left out. `me`'s own
    sessions (#1693) are looked at only when `starting()` names the conversation now starting (it is left out): its
    parent variables are then this very conversation's, so they do not leave it out."""
    found, others, late, unseen = [], [], False, False
    try:
        for name, rd in readers(me, own=True):
            own, started_me = name == me, any(os.environ.get(k) for k in rd.parent_env)
            sid = starting() if own and every is None else ""
            if every is None and (not sid if own else started_me):
                continue
            skip = every if every is not None else frozenset({sid} if own else ())
            try:
                more = _of_tool(name, rd, folders, deadline, p, skip, own or started_me, found, others,
                                every is not None)
                unseen, late = unseen or more, late or more and every is not None
            except (_Late, hookbudget.Exhausted):
                raise
            except Exception as e:  # noqa: BLE001 — one tool's reader must not hide another's stop
                hooktimeout.note(e, f"takeover find {name}")
                late |= every is not None               # a list says that it is not whole
    except _Late:
        if not found:
            raise
        late = True
    gone = _taken_over(found, me, folders, p)
    others += [s.mtime - TOGETHER_S for s in gone if not s.away]         # as in _of_tool
    found = _ranked([s for s in found if s not in gone])
    shown, rest = (found, []) if every is not None else (found[:SHOW], found[SHOW:])
    others += [x.mtime - TOGETHER_S for x in rest if not x.away]         # as in _of_tool
    return shown, others, late, len(rest) or (None if unseen else 0)


def _note(s: _Stop, others: list[float], p, lang: str) -> str:
    """What the person needs besides the quote: where it was opened or what it was changing, and that a newer
    conversation here may have gone on with it."""
    from .lang import say
    out = [say("takeover_note_above", p, lang=lang)] if s.above else \
        [say("takeover_note_away", p, lang=lang, where=_path(s.away))] if s.away else \
        [say("takeover_note_where", p, lang=lang, where=_path(", ".join(s.where)))] if s.where else []
    if s.st["left"]:
        out.append(say("takeover_note_left", p, lang=lang))
    if any(t > s.mtime for t in others):
        out.append(say("takeover_note_newer", p, lang=lang))
    return "".join(out)


def _say(s: _Stop, me: str, others: list[float], p, lang: str, row: bool = False) -> str:
    from .lang import say
    cmd = f"ccx handoff --from-transcript {s.tool}" \
        + (f" --session {s.sid}" if _SESSION_ID.fullmatch(s.sid) else "") + f" --to {me} --print"
    why, stopped = s.st["why"], s.verdict == "stopped"
    params = dict(other=s.tool, ago=_ago(_age(s.st, s.mtime), lang), ask=_quote(s.st["ask"]) or "?", cmd=cmd,
                  note=_note(s, others, p, lang),
                  why=say(f"takeover_why_{why or 'error'}", p, lang=lang) if stopped else "",
                  maybe="" if stopped else say("takeover_open_maybe" + (f"_{why}" if why in ("quota", "cut", "left") else ""),
                                               p, lang=lang))
    if row:
        return say("takeover_row" if stopped else "takeover_row_open", p, lang=lang, **params)
    hint = "hint_takeover" + ("" if stopped else "_open") + ("_self" if s.tool == me else "")
    return say(hint, p, lang=lang, **params)


def notice(me: str, folders: list[Path], p, hook: dict | None = None, deadline: float | None = None) -> str:
    """The notice for `me`, or ''. The sessions that stopped mid-task here: another tool's, or `me`'s own earlier ones
    when a new conversation starts (#1693); one gets the full notice, two a line each for the person to pick from.
    `commit(p)` afterwards marks them as shown."""
    global _pending
    from .lang import current, say
    _pending = []
    from . import quota_signals, transcript  # noqa: F401 — imported before the clock starts
    readers(me, own=True)                               # the readers' modules too
    deadline = deadline if deadline is not None else time.monotonic() + STEP_S
    got: dict = {}

    def given() -> dict:                                # the hook's input (read once)
        if "in" not in got:
            got["in"] = _hook_input() if hook is None else hook
        return got["in"]

    def starting() -> str:                              # this conversation's id
        return str(given().get("session_id") or "")

    if continues(given()):                             # its own earlier turns are its own context
        return ""
    stops, others, late, more = _stops(me, folders, p, deadline, starting)
    if not stops:                                       # late: what was found needs no telling, the rest was not seen
        return late_line(me, p, given()) if late else ""
    _pending = [{"key": s.key, "from": s.tool, "session": s.sid, "by": me,
                 "by_session": str(given().get("session_id") or "")} for s in stops]
    # no `by_session`: this conversation goes on with the last one of them (`took_over_from`)
    behind = [x for s in stops for x in s.before]
    for x in behind:                                    # it grows: one of them may itself have gone on with another
        behind += x.before
    _pending += [{"key": x.key, "from": x.tool, "session": x.sid, "by": me} for x in behind]
    lang = current(p)
    if len(stops) == 1:
        out = _say(stops[0], me, others, p, lang)
    else:
        one, two = (_say(s, me, others, p, lang, row=True) for s in stops)
        out = say("hint_takeover_two", p, lang=lang, one=one, two=two, more="" if more == 0 else say(
            "takeover_more" if more else "takeover_more_maybe", p, lang=lang, n=more or 0,
            cmd=f"ccx handoff --unfinished --to {me}"))
    return out + ("\n" + late_line(me, p, given()) if late else "")       # #1741: what was not looked at is said


def every_stop(to: str, skip: frozenset, cwd: Path, p) -> tuple[list[_Stop], list[float], bool]:
    """(all unfinished turns here of the last 72 hours, of every tool, newest first; the times of the other sessions
    here; whether some could not be looked at). For a command a person waits for: it looks at everything."""
    folders = scope(cwd)
    try:
        return _stops(to, folders, p, time.monotonic() + LIST_S, str, skip)[:3] if folders else ([], [], False)
    except _Late:
        return [], [], True


def unfinished(to: str, skip: frozenset, cwd: Path, p) -> str:
    """`ccx handoff --unfinished`: every unfinished turn of the last 72 h about this folder, shown before or not, a line
    each; read-only, marks nothing. `to`: who will take one over; `skip`: the ids of sessions to leave out: the one
    asking, which when its id is not known is told by having been written to just now."""
    from .lang import current, say
    lang = current(p)
    stops, others, late = every_stop(to, skip, cwd, p)
    to = to if known(to) else "any"
    out = [f"{i}. " + _say(s, to, others, p, lang, row=True) for i, s in enumerate(stops, 1)]
    return "\n".join([say("takeover_list" if out else "takeover_list_none", p, lang=lang, n=len(out)), *out,
                      *([say("takeover_list_late", p, lang=lang)] if late else [])])


def scope(cwd: Path) -> list[Path]:
    """The folders whose sessions count as this workspace's: the folder itself and, inside a repository, the top of
    this working tree (the nearest folder holding `.git`, a directory or a worktree's file: never the main checkout
    of a worktree, never a repository further up). The home folder and the folders above it are no workspace: []
    there, and the search for `.git` stops below them. A few stats, no git process."""
    d = Path(cwd).resolve()
    home = Path.home().resolve()
    stop = {home, *home.parents}
    if d in stop:
        return []
    for x in (d, *d.parents):
        if x in stop:
            break
        if _repo(x):
            return list(dict.fromkeys((d, x)))
    return [d]


def _writable(p) -> bool:
    """Can the shown mark be written? If not, say nothing: the same notice would come back at every start."""
    try:
        p.state.mkdir(parents=True, exist_ok=True)
        with open(p.state / "takeover.lock", "a+b"):
            return True
    except OSError:
        return False


def late_line(me: str, p, hook: dict | None = None) -> str:
    """#1741: the one line said when the check did not finish (the step's limit, or the hook's when it is cut off
    during the step): not silence, which reads as nothing to take over. Gives each read-only command whole, ready to
    run: another tool's newest session, and `me`'s own earlier conversation by passing over this one (its id from the
    hook's input; without a usable id that command is left out, since it would read this conversation)."""
    from .lang import say
    names = [name for name, _ in readers(me, own=True)]
    cmds = [f"`ccx handoff --from-transcript {n} --to {me} --print`" for n in names if n != me]
    sid = str((hook or {}).get("session_id") or "")
    if me in names and _SESSION_ID.fullmatch(sid):
        cmds.append(say("takeover_late_own", p, cmd=f"`ccx handoff --from-transcript {me} --skip-session {sid} "
                                                     f"--to {me} --print`"))
    if not cmds:
        return ""
    return say("hint_takeover_late", p, cmds="; ".join(cmds))


def _applies(me: str | None, cwd: Path, p) -> list[Path]:
    """The folders to search when the notice applies to `me` here, else []."""
    if not receives(me) or os.environ.get("CCX_ROLE") == "subagent" or not on(p):
        return []
    here = scope(cwd)
    return here if here and _writable(p) else []


def continues(hook: dict | None) -> bool:
    """The hook's input says the conversation continues (resume, compact): never a notice, nor a late line."""
    return str((hook or {}).get("source") or "") in NOT_NEW


def pending_line(me: str | None, cwd: Path, p, *, hook: dict | None = None) -> str:
    """What a hook cut off at its own limit during this step prints in its place (saved before the step runs, #1741):
    `late_line` when the notice applies here, else ''. `hook`: the hook's input, read already by the caller (it can
    be read only once); a continuing conversation gets nothing. Never raises."""
    try:
        return late_line(me, p, hook) if not continues(hook) and _applies(me, cwd, p) else ""
    except hookbudget.Exhausted:
        raise
    except Exception as e:  # noqa: BLE001 — never break session start
        hooktimeout.note(e, "takeover late line")
        return ""


def start_line(me: str | None, cwd: Path, p, skip: bool = False, *, hook: dict | None = None) -> str:
    """`notice` for the session-start hook in folder `cwd`: '' when switched off, for a sub-agent, outside a
    workspace (`scope`), or on any failure (noted, never raised). `skip`: a handoff to me or a relay notice already
    covers it; nothing is shown or marked (it comes at a later start). `hook`: the hook's input if already read."""
    global _pending
    _pending = []
    try:
        if not receives(me) or os.environ.get("CCX_ROLE") == "subagent" or not on(p):
            return ""
        if skip:                                        # a handoff or relay notice covers it: nothing shown, nothing marked
            return ""
        here = scope(cwd)
        if not here or not _writable(p):
            return ""
        hook = _hook_input() if hook is None else hook   # read here: a late check must know whether it continues
        return notice(me, here, p, hook=hook)
    except hookbudget.Exhausted:
        raise
    except _Late:
        _pending = []
        hooktimeout.note("Late", "takeover notice")      # counted in `ccx doctor`, as a step that ran out of time
        try:
            return "" if continues(hook) else late_line(me, p, hook)
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, "takeover late line")
            return ""
    except Exception as e:  # noqa: BLE001 — never break session start
        _pending = []
        hooktimeout.note(e, "takeover notice")
        return ""


# what ccx/went_on.py uses of it as well
ago, folder_of, locked, main_tree, quoted, within, writable = _ago, _folder, _locked, _main_tree, _quote, _within, _writable
SESSION_ID = _SESSION_ID
