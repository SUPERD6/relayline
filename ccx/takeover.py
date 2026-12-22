"""Session start: another tool's session in this folder stopped mid-task (#1201), or this tool's own earlier
conversation there (#1693). Experimental: the formats read
were checked against source code and synthetic files, not yet against a real stop of either tool.

Two layers. This module is the one shared flow: what counts as stopped mid-task (`verdict`), how old is too old,
showing a stop once (`commit`), what the new lead is told (`notice`), and when to say nothing at all (`start_line`).
Each tool brings only its own `Reader` (named by `takeover` in its adapter, `ccx/agents/<name>.py`): where its
sessions for a folder are, where the last turn of one stands, and which variables show it started this process. A
tool whose adapter names no reader is skipped quietly. Adding a tool = adding its reader; nothing here changes.
Readers today: `ccx/agents/takeover_claude.py`, `ccx/agents/takeover_codex.py`, `ccx/agents/agy_transcript.py`.

`ccx mem delta --as <tool>` (the session-start hook) calls `start_line`. When the newest main session of another tool
in this folder has a last turn that changed files or ran commands and then either ended on a usage limit or an
error, or has no finish mark at all, the new lead gets a short notice once, with the read-only command that
assembles the handoff (`ccx handoff --from-transcript ... --print`). No finish mark is never taken as "stopped": the
old session may still be running (waiting on a long command, a sub-agent or an approval), so that notice says to
read only and ask first.

Rather no notice than a wrong one: a finished turn, a turn the person stopped themselves, a turn waiting on the
person's answer, a turn that only read or answered, a stop older than MAX_AGE_S, or anything that cannot be read says
nothing. The exception is time (#1741): a check that did not finish says so in one line (`late_line`). No model, no network, no git; at most STEP_S seconds, and a reader reads at most TAIL + SCAN bytes of a file.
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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import hookbudget, hooktimeout

TAIL = 256 * 1024           # bytes parsed from the end of a session file
SCAN = 16 << 20             # bytes searched further back, only when the tail does not show where the turn began
CHUNK = 1 << 20
WINDOW = 64 * 1024          # bytes parsed around a mark found further back
MAX_AGE_S = 72 * 3600       # a stop older than this is not mentioned (a weekend in between still counts)
OWN_QUIET_S = 120                   # #1693: the same tool's own unfinished turn counts once quiet this long
STEP_S = 1.0                # this step's own share of the session-start time limit (#1741: 0.03 s idle on a Windows
                            # desktop, up to 0.32 s with every core busy, so 0.5 s left too little margin)
SEEN_DAYS = 14
SEEN_MAX = 200
NOT_NEW = ("resume", "compact")     # hook sources that continue a conversation: no notice, nothing marked
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,79}")
_QUOTA_WORDS = re.compile(r"usage limit|limit reached|hit your (?:\S+ )?limit|spend limit|quota", re.I)
_pending: dict | None = None        # the notice computed last, marked as shown by commit()


@dataclass(frozen=True)
class Reader:
    """What one tool tells the shared flow. Both functions may raise: a reader that fails is noted and skipped.

    find(folders, deadline) -> (file, session id, mtime, size) | None: the tool's newest *main* session (not one
        ccx or another agent started) belonging to one of these folders, written in the last MAX_AGE_S
        (`recent_files` filters that). Call `check(deadline)` in loops. A `find` that also takes `skip` (session ids
        to pass over, #1693) is asked about the tool's own earlier conversations too, for a new one of the same tool.
    read(file, size, deadline) -> dict: where its last turn stands, a `blank()` filled in:
        turn   None (not seen) | "open" (begun, no finish mark) | "asking" (waiting on the person's answer) |
               "done" | "interrupted" (the person stopped it) | "stopped" (ended on a usage limit or an error)
        work   the turn changed files or ran commands (reading alone is not work)
        why    "quota" | "error" when stopped;  ask  the person's last request (raw: the flow redacts it)
        marks  turn boundaries were seen at all (False = the format was not understood: no notice)
        key    what identifies this turn, so the same stop is shown once and a later one again
        at     the ISO time of the last record read ("" = the file's mtime is used)
        `tail`, `rfind_back`, `lines_between` read a file's end and search back within TAIL + SCAN.
        `check` raises `Late` past the deadline: let it (and hookbudget.Exhausted) through, never catch it with a
        broad `except Exception`. `full` and `final` in `blank()` are free for a reader's own use.
    parent_env: variables set when this tool started the current process (its own session is then busy waiting
        on this one, not stopped): that tool is skipped."""
    find: Callable
    read: Callable
    parent_env: tuple = ()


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


def recent_files(entries, prefix: str, now: float) -> list[tuple[float, int, Path]]:
    """(mtime, size, path) of the regular files among these scandir entries whose name starts with `prefix`,
    written in the last MAX_AGE_S, newest first."""
    out = []
    for e in entries:
        if not e.name.startswith(prefix):
            continue
        try:
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat()                               # free on Windows: scandir already has it
        except OSError:
            continue
        if now - st.st_mtime <= MAX_AGE_S:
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


def tail(fh, size: int) -> tuple[int, list[str]]:
    """(where the whole lines of the file's last TAIL bytes begin, those lines). The line cut by the tail's start is
    left to a search further back."""
    start = max(0, size - TAIL)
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


def blank() -> dict:
    return {"turn": None, "work": False, "ask": "", "why": "", "marks": False, "key": "", "at": "", "full": False,
            "final": None}


def stamp(e: dict, st: dict) -> None:
    t = e.get("timestamp")
    if isinstance(t, str) and t:
        st["at"] = t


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


# ------------------------------------------------------------------ shown once
def _seen_file(p) -> Path:
    return p.state / "takeover-seen.json"


def _seen(p) -> dict:
    try:
        d = json.loads(_seen_file(p).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def commit(p) -> None:
    """Mark the notice computed last as shown, once it is in the hook's output. Never raises."""
    global _pending
    rec, _pending = _pending, None
    if not rec:
        return
    try:
        with _locked(p):
            now = time.time()
            d = {k: v for k, v in _seen(p).items()
                 if isinstance(v, dict) and isinstance(v.get("at"), (int, float)) and now - v["at"] < SEEN_DAYS * 86400}
            key = rec.pop("key")
            d[key] = {**rec, "at": now}
            d = dict(sorted(d.items(), key=lambda kv: kv[1]["at"])[-SEEN_MAX:])
            f = _seen_file(p)
            tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
            try:
                tmp.write_text(json.dumps(d), encoding="utf-8")
                os.replace(tmp, f)
            finally:
                tmp.unlink(missing_ok=True)                 # gone after os.replace; left behind only on a failure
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
    """The notice that `agent` session `session` was opened with, if it is in the hub: {"from", "session"}."""
    for v in _seen(p).values():
        if isinstance(v, dict) and v.get("by") == agent and v.get("by_session") == session:
            return {"from": v.get("from"), "session": v.get("session")}
    return None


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
    from .transcript import redact
    t = " ".join(redact(text).split())
    t = t.translate(str.maketrans({'"': "'", "[": "(", "]": ")", "`": "'", "“": "'", "”": "'"}))
    return t if len(t) <= 100 else t[:99] + "…"


def _own_find(rd: Reader) -> bool:
    """Can this reader's `find` leave out named sessions (`skip`)? Only then are a tool's own sessions looked at."""
    import inspect
    try:
        return "skip" in inspect.signature(rd.find).parameters
    except (TypeError, ValueError):
        return False


def _stops(rds: list[tuple[str, Reader]], folders: list[Path], deadline: float, me: str = "",
           current: Callable[[], str] | None = None):
    """(other, file, session id, mtime, size, state) of each tool's newest main session here, newest first, whatever
    its verdict. A tool that started this process, or whose reader fails, is left out. `me`'s own sessions (#1693) are
    looked at only when `current()` names the conversation now starting (it is left out) and its reader can skip it:
    its parent variables are then this very conversation's, so they do not leave it out."""
    found = []
    for name, rd in rds:
        try:
            if name == me:
                sid = current() if current and _own_find(rd) else ""
                if not sid:
                    continue
                hit = rd.find(folders, deadline, skip={sid})
            elif any(os.environ.get(k) for k in rd.parent_env):
                continue
            else:
                hit = rd.find(folders, deadline)
            if hit:
                f, sid, mtime, size = hit
                found.append((name, rd, Path(f), str(sid or ""), float(mtime), int(size)))
        except (_Late, hookbudget.Exhausted):
            raise
        except Exception as e:  # noqa: BLE001 — one tool's reader must not hide another's stop
            hooktimeout.note(e, f"takeover find {name}")
            continue
    for name, rd, f, sid, mtime, size in sorted(found, key=lambda x: x[4], reverse=True):
        try:
            st = rd.read(f, size, deadline)
        except (_Late, hookbudget.Exhausted):
            raise
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, f"takeover read {name}")
            continue
        yield name, f, sid, mtime, size, st


def notice(me: str, folders: list[Path], p, hook: dict | None = None, deadline: float | None = None) -> str:
    """The notice for `me`, or ''. The newest session that stopped mid-task wins: another tool's, or `me`'s own earlier
    one when a new conversation starts (#1693); `commit(p)` afterwards marks it as shown."""
    global _pending
    from .lang import current, say
    _pending = None
    from . import quota_signals, transcript  # noqa: F401 — imported before the clock starts
    rds = readers(me, own=True)                         # the readers' modules too
    deadline = deadline if deadline is not None else time.monotonic() + STEP_S
    got: dict = {}

    def starting() -> str:                              # this conversation's id, from the hook's input (read once)
        if "in" not in got:
            got["in"] = _hook_input() if hook is None else hook
        if str(got["in"].get("source") or "") in NOT_NEW:
            return ""                                   # it continues: its own earlier turns are its own context
        return str(got["in"].get("session_id") or "")

    for other, f, sid, mtime, size, st in _stops(rds, folders, deadline, me, starting):
        v = verdict(st)
        age = _age(st, mtime)
        if v is None or age > MAX_AGE_S:
            continue
        own = other == me
        if own and v == "open" and time.time() - mtime < OWN_QUIET_S:
            continue                                    # written just now: likely another window, still working
        key = digest(f"{other}|{sid or f.name}|{st['key'] or (size if v == 'stopped' else 'open')}"
                     + ("|open" if own and v == "open" else ""))   # its own: a later stop of that turn is said again
        if key in _seen(p):
            continue
        hook = got["in"] if "in" in got else _hook_input() if hook is None else hook
        if str(hook.get("source") or "") in NOT_NEW:
            return ""
        _pending = {"key": key, "from": other, "session": sid, "by": me,
                    "by_session": str(hook.get("session_id") or "")}
        lang = current(p)
        cmd = f"ccx handoff --from-transcript {other}" \
            + (f" --session {sid}" if _SESSION_ID.fullmatch(sid or "") else "") + f" --to {me} --print"
        params = dict(other=other, ago=_ago(age, lang), ask=_quote(st["ask"]) or "?", cmd=cmd)
        self_ = "_self" if own else ""
        if v == "stopped":
            return say(f"hint_takeover{self_}", p, lang=lang, why=say(f"takeover_why_{st['why'] or 'error'}", p, lang=lang),
                       **params)
        maybe = say("takeover_open_maybe_quota" if st["why"] == "quota" else "takeover_open_maybe", p, lang=lang)
        return say(f"hint_takeover_open{self_}", p, lang=lang, maybe=maybe, **params)
    return ""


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
        if (x / ".git").exists():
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


def _applies(me: str | None, cwd: Path, p, skip: bool) -> list[Path]:
    """The folders to search when the notice applies to `me` here, else []."""
    if not receives(me) or os.environ.get("CCX_ROLE") == "subagent" or skip or not on(p):
        return []
    here = scope(cwd)
    return here if here and _writable(p) else []


def _continues(hook: dict | None) -> bool:
    """The hook's input says the conversation continues (resume, compact): never a notice, nor a late line."""
    return str((hook or {}).get("source") or "") in NOT_NEW


def pending_line(me: str | None, cwd: Path, p, skip: bool = False, *, hook: dict | None = None) -> str:
    """What a hook cut off at its own limit during this step prints in its place (saved before the step runs, #1741):
    `late_line` when the notice applies here, else ''. `hook`: the hook's input, read already by the caller (it can
    be read only once); a continuing conversation gets nothing. Never raises."""
    try:
        return late_line(me, p, hook) if not _continues(hook) and _applies(me, cwd, p, skip) else ""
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
    _pending = None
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
        _pending = None
        hooktimeout.note("Late", "takeover notice")      # counted in `ccx doctor`, as a step that ran out of time
        try:
            return "" if _continues(hook) else late_line(me, p, hook)
        except Exception as e:  # noqa: BLE001
            hooktimeout.note(e, "takeover late line")
            return ""
    except Exception as e:  # noqa: BLE001 — never break session start
        _pending = None
        hooktimeout.note(e, "takeover notice")
        return ""
