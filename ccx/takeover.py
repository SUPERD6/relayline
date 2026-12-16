"""Session start: the other tool's session in this folder stopped mid-task (#1201). Experimental: the formats below
were checked against source code and synthetic files, not yet against a real stop of either tool.

`ccx mem delta --as <tool>` (the SessionStart hook of both tools) calls `start_line`. It looks at the other tool's
newest main session in this folder (Codex: `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl`, first line's cwd; Claude
Code: `<claude home>/projects/<folder>/*.jsonl`) and reads the end of that file. When its last turn changed files or
ran commands and then either ended on a usage limit or an error, or has no finish mark at all, the new lead gets a
short notice once, with the read-only command that assembles the whole handoff (`ccx handoff --from-transcript ...
--print`). No finish mark is never taken as "stopped": the old session may still be running (waiting on a long
command, a sub-agent or an approval), so that notice says to read only and ask first.

Rather no notice than a wrong one: a finished turn, a turn the person stopped themselves, a turn waiting on the
person's answer, a turn that only read or answered, a stop older than MAX_AGE_S, or anything that cannot be read says
nothing. No model, no network, no git; at most STEP_S seconds and SCAN bytes of one file.

Event names, checked against openai/codex main (codex-rs/protocol/src/protocol.rs, codex-rs/rollout/src/policy.rs,
2026-12-16): `task_started` / `task_complete` (aliases `turn_started` / `turn_complete`), `turn_aborted` with `reason`
interrupted | replaced | review_ended | budget_limited; `task_complete` and `turn_aborted` may carry `error`; `error`
events themselves are not written to the rollout. Claude Code: user / assistant records, `tool_use` blocks, an
assistant record with `isApiErrorMessage` for an API error (usage limit included)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from . import hookbudget, hooktimeout

TAIL = 256 * 1024           # bytes parsed from the end of a session file
SCAN = 16 << 20             # bytes searched further back, only when the tail does not show where the turn began
CHUNK = 1 << 20
WINDOW = 64 * 1024          # bytes parsed around a turn mark found further back
MAX_AGE_S = 72 * 3600       # a stop older than this is not mentioned (a weekend in between still counts)
FOLDER_DAYS = 30            # Codex date folders (the day a session began) looked in: a resumed session stays in its own
MAX_HEADERS = 40            # Codex first lines read before giving up
MAX_FILES = 20              # Claude files looked at before giving up
HEAD = 64 * 1024            # bytes of a Claude file's start read to tell a delegated session
STEP_S = 0.5                # this step's own share of the session-start time limit
SEEN_DAYS = 14
SEEN_MAX = 200
NOT_NEW = ("resume", "compact")     # hook sources that continue a conversation: no notice, nothing marked
OTHER = {"claude": "codex", "codex": "claude"}
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,79}")
# what counts as work: changing files or running commands (or a sub-agent doing that); reading does not
CLAUDE_WORK = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "Task", "Agent"}
CLAUDE_ASK = {"AskUserQuestion", "ExitPlanMode"}
CODEX_NOT_WORK = {"update_plan", "view_image", "web_search", "request_user_input", "list_mcp_resources",
                  "list_mcp_resource_templates", "read_mcp_resource"}
CODEX_ASK = {"request_user_input"}
_MARKS = (b'"task_started"', b'"turn_started"', b'"task_complete"', b'"turn_complete"', b'"turn_aborted"')
_QUOTA_WORDS = re.compile(r"usage limit|limit reached|hit your (?:\S+ )?limit|spend limit|quota", re.I)
_pending: dict | None = None        # the notice computed last, marked as shown by commit()


class _Late(Exception):
    """This step ran past STEP_S: give up quietly."""


def on(p) -> bool:
    """`hooks.takeover` (default true); false switches the notice off."""
    from .config import load_config
    return (load_config(p).get("hooks") or {}).get("takeover", True) is not False


def _check(deadline: float) -> None:
    hookbudget.check()
    if time.monotonic() > deadline:
        raise _Late()


# ------------------------------------------------------------------ finding the other tool's session
def _codex_files(home: Path, now: float) -> list[tuple[float, int, Path]]:
    """(mtime, size, path) of Codex sessions written in the last MAX_AGE_S, newest first, from the date folders of
    the last FOLDER_DAYS days (a session resumed later keeps writing in the folder of the day it began)."""
    base = home / "sessions"
    first = date.fromtimestamp(now) - timedelta(days=FOLDER_DAYS)
    folders = [base]                                   # a flat layout: files right under sessions/
    for y in _subdirs(base):
        if not (y.name.isdigit() and int(y.name) >= first.year):
            continue
        for m in _subdirs(y):
            if not (m.name.isdigit() and (int(y.name), int(m.name)) >= (first.year, first.month)):
                continue
            for d in _subdirs(m):
                try:
                    if date(int(y.name), int(m.name), int(d.name)) >= first:
                        folders.append(d)
                except ValueError:
                    continue
    return _recent((e for d in folders for e in _entries(d)), "rollout-", now)


def _subdirs(d: Path) -> list[Path]:
    try:
        with os.scandir(d) as it:
            return [Path(e.path) for e in it if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _entries(d: Path) -> list:
    try:
        with os.scandir(d) as it:
            return [e for e in it if e.name.endswith(".jsonl")]
    except OSError:
        return []


def _recent(entries, prefix: str, now: float) -> list[tuple[float, int, Path]]:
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


def _codex_main(f: Path, here: set[str]) -> str | None:
    """The session id when f is a main (not ccx-run, not spawned) Codex session in one of these folders."""
    from .sessionmeta import header
    from .transcript import _resolved
    from .usage import codex_parent
    try:
        meta = header(f)
        if not isinstance(meta, dict) or _resolved(meta.get("cwd")) not in here:
            return None
        if meta.get("originator") == "codex_exec" or codex_parent(meta):
            return None
    except (OSError, ValueError, UnicodeError, AttributeError, TypeError, RecursionError):
        return None
    return str(meta.get("id") or meta.get("session_id") or "")


def _claude_delegated(f: Path) -> bool:
    """Is f a session another agent started (its first real user turn is a task brief)? Only its first HEAD bytes."""
    from .transcript import _TASK_BRIEF, _user_text
    try:
        with open(f, "rb") as fh:
            lines = fh.read(HEAD).decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    for line in lines:
        e = _json(line)
        if not isinstance(e, dict) or e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        text = _user_text(_claude_text(msg.get("content")))
        if text:
            return bool(_TASK_BRIEF.search(text))
    return False


def find(other: str, folders: list[Path], deadline: float) -> tuple[Path, str, float, int] | None:
    """(file, session id, mtime, size) of `other`'s newest main session in these folders, written in MAX_AGE_S."""
    from .config import claude_home, codex_home
    from .transcript import _resolved, claude_project_dirs
    here = {_resolved(x) for x in folders}
    now = time.time()
    if other == "codex":
        for mtime, size, f in _codex_files(codex_home(), now)[:MAX_HEADERS]:
            _check(deadline)
            sid = _codex_main(f, here)
            if sid is not None:
                return f, sid, mtime, size
        return None
    dirs = list(dict.fromkeys(d for x in folders for d in claude_project_dirs(x, claude_home())))
    for mtime, size, f in _recent((e for d in dirs for e in _entries(d)), "", now)[:MAX_FILES]:
        _check(deadline)
        if not _claude_delegated(f):
            return f, f.stem, mtime, size
    return None


# ------------------------------------------------------------------ reading where the last turn stands
def _json(line):
    from .config import loads_deep_safe
    try:
        return loads_deep_safe(line)
    except (ValueError, RecursionError):
        return None


def _lines(fh, start: int, end: int, whole_first: bool = False) -> list[str]:
    """The lines between byte offsets; the first is dropped when `start` may cut it."""
    fh.seek(start)
    data = fh.read(max(0, end - start))
    if start and not whole_first:
        nl = data.find(b"\n")
        data = data[nl + 1:] if nl >= 0 else b""
    return data.decode("utf-8", "replace").splitlines()


def _rfind_back(fh, end: int, deadline: float, needles: tuple[bytes, ...], wanted=None) -> int | None:
    """The start of the last line before `end` (at most SCAN back) holding one of the needles and, when `wanted`
    is given, for which wanted(line) is true."""
    lo = max(0, end - SCAN)
    pos, carry = end, b""
    while pos > lo:
        _check(deadline)
        start = max(lo, pos - CHUNK)
        fh.seek(start)
        buf = fh.read(pos - start) + carry
        lines = buf.split(b"\n")
        carry = lines[0] if start > 0 else b""
        body = lines[1:] if start > 0 else lines
        at = start + len(buf)                           # end of the line looked at; walks back line by line
        for line in reversed(body):
            line_start = at - len(line)
            if any(n in line for n in needles) and (wanted is None or wanted(line)):
                return line_start
            at = line_start - 1
        pos = start
    return None


def _claude_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _stamp(e: dict, st: dict) -> None:
    t = e.get("timestamp")
    if isinstance(t, str) and t:
        st["at"] = t


def _blank() -> dict:
    # turn: None | open | asking | done | interrupted | stopped; key: what identifies the last turn
    return {"turn": None, "work": False, "ask": "", "why": "", "marks": False, "key": "", "at": "", "full": False,
            "final": None}


def claude_state(lines: list[str], st: dict | None = None) -> dict:
    from .transcript import _user_text
    st = st or _blank()
    for line in lines:
        e = _json(line)
        if not isinstance(e, dict) or e.get("isSidechain") or e.get("isMeta") or e.get("isCompactSummary"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        content = msg.get("content")
        blocks = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
        if e.get("type") == "user":
            raw = _claude_text(content)
            if "[Request interrupted by user" in raw:
                st.update(turn="interrupted", marks=True)
                _stamp(e, st)
                continue
            ask = _user_text(raw)
            if ask:
                st.update(turn="open", work=False, ask=ask, key=str(e.get("uuid") or e.get("timestamp") or ""))
                _stamp(e, st)
            elif any(c.get("type") == "tool_result" for c in blocks) and st["turn"] == "asking":
                st["turn"] = "open"                     # the person answered; the agent goes on
                _stamp(e, st)
        elif e.get("type") == "assistant":
            st["marks"] = True
            _stamp(e, st)
            text = _claude_text(content)
            uses = [str(c.get("name") or "") for c in blocks if c.get("type") == "tool_use"]
            if e.get("isApiErrorMessage"):               # before "text only = done": an API error is text only too
                st.update(turn="stopped", why="quota" if _quota(text) else "error")
            elif uses:
                st["work"] = st["work"] or any(u in CLAUDE_WORK or u.endswith("apply_patch") for u in uses)
                st["turn"] = "asking" if uses[-1] in CLAUDE_ASK else "open"
            elif text.strip():
                st["turn"] = "done"
    return st


def codex_state(lines: list[str], st: dict | None = None) -> dict:
    from .transcript import _user_text
    st = st or _blank()
    for line in lines:
        e = _json(line)
        pl = e.get("payload") if isinstance(e, dict) else None
        if not isinstance(pl, dict):
            continue
        kind, typ = e.get("type"), pl.get("type")
        item = pl.get("item") if isinstance(pl.get("item"), dict) else {}
        if kind == "event_msg" and typ in ("task_started", "turn_started"):
            st.update(turn="open", work=False, marks=True, final=None,
                      key=str(pl.get("turn_id") or e.get("timestamp") or ""))
        elif kind == "event_msg" and typ in ("task_complete", "turn_complete"):
            st["marks"] = True
            if pl.get("error"):
                st.update(turn="stopped", why=_codex_why(pl["error"]))
            else:
                st.update(turn="done", final=pl.get("last_agent_message"))
        elif kind == "event_msg" and typ == "turn_aborted":
            st["marks"] = True
            if pl.get("reason") == "budget_limited":
                st.update(turn="stopped", why="quota")
            elif pl.get("reason") != "interrupted" and pl.get("error"):
                st.update(turn="stopped", why=_codex_why(pl["error"]))
            else:                                       # the person stopped it, or another turn replaced it
                st["turn"] = "interrupted"
        elif kind == "event_msg" and typ == "token_count":
            st["full"] = _rate_full(pl.get("rate_limits"))
        elif kind == "event_msg" and typ in ("patch_apply_end", "exec_command_end"):
            st["work"] = True
        elif kind == "event_msg" and typ == "item_completed" and item.get("type") in ("CommandExecution", "FileChange"):
            st["work"] = True
        elif kind == "response_item" and typ in ("function_call", "custom_tool_call", "local_shell_call"):
            name = str(pl.get("name") or "")
            st["work"] = st["work"] or name not in CODEX_NOT_WORK
            if name in CODEX_ASK and st["turn"] == "open":
                st["turn"] = "asking"
        elif kind == "response_item" and typ in ("function_call_output", "custom_tool_call_output"):
            if st["turn"] == "asking":
                st["turn"] = "open"
        else:
            raw = None
            if kind == "event_msg" and typ == "user_message":
                raw = pl.get("message")
            elif kind == "event_msg" and typ == "item_completed" and item.get("type") == "UserMessage":
                raw = "".join(str(c.get("text") or "") for c in item.get("content") or [] if isinstance(c, dict))
            elif kind == "response_item" and typ == "message" and pl.get("role") == "user":
                raw = "".join(str(c.get("text") or "") for c in pl.get("content") or [] if isinstance(c, dict))
            ask = _user_text(raw) if isinstance(raw, str) else None
            if ask:
                st["ask"] = ask
                if st["turn"] not in ("open", "asking"):
                    st.update(turn="open", work=False, key=_digest(f"{st['key']}|{ask}"))
            else:
                continue
        if isinstance(e, dict):
            _stamp(e, st)
    if st["turn"] == "open" and st["full"]:
        st.update(turn="stopped", why="quota")
    # a usage limit that ended the turn with a plain task_complete: no answer, the window full (not seen for real)
    if st["turn"] == "done" and st["work"] and st["full"] and not (st["final"] or "").strip():
        st.update(turn="stopped", why="quota")
    return st


def _rate_full(limits) -> bool:
    if not isinstance(limits, dict):
        return False
    for w in (limits.get("primary"), limits.get("secondary")):
        try:
            if isinstance(w, dict) and float(w.get("used_percent")) >= 100:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _codex_why(err) -> str:
    info = err[:2000] if isinstance(err, str) else json.dumps(err, ensure_ascii=False, default=str)[:2000]
    return "quota" if re.search(r"usage_limit|spend_limit|budget_limit", info) or _quota(info) else "error"


def _quota(text: str) -> bool:
    from .quota_signals import identify
    try:
        if identify(text or "")["kind"] == "quota":
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(_QUOTA_WORDS.search(text or ""))


def _digest(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()[:16]


def _codex_mark(line: bytes) -> bool:
    e = _json(line.decode("utf-8", "replace"))
    pl = e.get("payload") if isinstance(e, dict) else None
    return isinstance(pl, dict) and e.get("type") == "event_msg" and pl.get("type") in (
        "task_started", "turn_started", "task_complete", "turn_complete", "turn_aborted")


def _claude_prompt(line: bytes) -> bool:
    from .transcript import _user_text
    if b'"tool_result"' in line:
        return False
    e = _json(line.decode("utf-8", "replace"))
    if not isinstance(e, dict) or e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain") \
            or e.get("isCompactSummary"):
        return False
    msg = e.get("message") if isinstance(e.get("message"), dict) else {}
    raw = _claude_text(msg.get("content"))
    return "[Request interrupted by user" not in raw and bool(_user_text(raw))


def read_state(other: str, f: Path, size: int, deadline: float) -> dict:
    """Where the last turn of `other`'s session file stands: its last TAIL bytes, and when they do not show where
    that turn began, the turn's start found by a byte search further back (at most SCAN)."""
    with open(f, "rb") as fh:
        tail_start = max(0, size - TAIL)
        fh.seek(tail_start)
        data = fh.read(size - tail_start)
        if tail_start:                                  # the line cut by tail_start belongs to the search further back
            nl = data.find(b"\n")
            tail_start, data = (tail_start + nl + 1, data[nl + 1:]) if nl >= 0 else (size, b"")
        tail = data.decode("utf-8", "replace").splitlines()
        if other == "codex":
            st = codex_state(tail)
            if tail_start and not st["marks"]:
                at = _rfind_back(fh, tail_start, deadline, _MARKS, _codex_mark)
                if at is not None:
                    st = codex_state(_lines(fh, max(0, at - WINDOW), min(at + WINDOW, tail_start), at - WINDOW <= 0))
                    st = codex_state(tail, st)
                elif tail_start > SCAN and st["work"] and st["turn"] is None:
                    # the search stopped at SCAN, not at the file's start: one turn longer than SCAN, still going
                    st.update(turn="open", marks=True, key=_digest(f.name))
            return st
        st = claude_state(tail)
        if tail_start and not st["ask"] and (st["turn"] is None or verdict(st) is not None):
            at = _rfind_back(fh, tail_start, deadline, (b'"user"',), _claude_prompt)
            if at is not None:
                first = claude_state(_lines(fh, at, min(at + WINDOW, tail_start), True))
                if first["ask"]:
                    st.update(ask=first["ask"], key=first["key"])
                    if st["turn"] is None and first["turn"] is not None:
                        st = claude_state(tail, first)
        return st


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


# ------------------------------------------------------------------ the notice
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
            tmp.write_text(json.dumps(d), encoding="utf-8")
            os.replace(tmp, f)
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


def _hook_input() -> dict:
    """The hook's JSON on stdin ({"source", "session_id", ...}); {} when there is none within a moment."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    box: list = []

    def read():
        # os.read, not sys.stdin.buffer.read: a thread left waiting in the buffered reader holds its lock, and
        # interpreter shutdown then dies with "could not acquire lock for <stdin>" (non-zero exit, no hook output)
        try:
            fd, got = sys.stdin.fileno(), []
            while sum(map(len, got)) < (1 << 20):
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                got.append(chunk)
            box.append(b"".join(got))
        except Exception:  # noqa: BLE001
            pass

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


def notice(me: str, folders: list[Path], p, hook: dict | None = None, deadline: float | None = None) -> str:
    """The notice for `me` (claude | codex), or ''. `commit(p)` afterwards marks it as shown."""
    global _pending
    from .lang import current, say
    _pending = None
    other = OTHER.get(me)
    if not other:
        return ""
    from . import quota_signals, sessionmeta, transcript, usage  # noqa: F401 — imported before the clock starts
    deadline = deadline if deadline is not None else time.monotonic() + STEP_S
    found = find(other, folders, deadline)
    if not found:
        return ""
    f, sid, mtime, size = found
    st = read_state(other, f, size, deadline)
    v = verdict(st)
    age = _age(st, mtime)
    if v is None or age > MAX_AGE_S:
        return ""
    key = _digest(f"{other}|{sid or f.name}|{st['key'] or (size if v == 'stopped' else 'open')}")
    if key in _seen(p):
        return ""
    hook = _hook_input() if hook is None else hook
    if str(hook.get("source") or "") in NOT_NEW:
        return ""
    _pending = {"key": key, "from": other, "session": sid, "by": me, "by_session": str(hook.get("session_id") or "")}
    lang = current(p)
    cmd = f"ccx handoff --from-transcript {other}" + (f" --session {sid}" if _SESSION_ID.fullmatch(sid or "") else "") \
        + f" --to {me} --print"
    params = dict(other=other, ago=_ago(age, lang), ask=_quote(st["ask"]) or "?", cmd=cmd)
    if v == "stopped":
        return say("hint_takeover", p, lang=lang, why=say(f"takeover_why_{st['why'] or 'error'}", p, lang=lang),
                   **params)
    return say("hint_takeover_open", p, lang=lang, **params)


def _inside_other(me: str) -> bool:
    """Started by the other tool itself (Claude Code's Bash running `codex`, Codex running `claude -p`): that
    tool's own session is the parent, busy waiting on this one, not a stop to take over. The variables are the ones
    `lead_identity` (ccx/commands/common.py) reads."""
    from .commands.common import CODEX_RUN_VARS
    env = os.environ
    if me == "codex":
        return bool(env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"))
    return any(env.get(k) for k in CODEX_RUN_VARS)


def start_line(me: str | None, folders: list[Path], p, skip: bool = False) -> str:
    """`notice` for the session-start hook: '' when switched off, for a sub-agent, or on any failure (noted, never
    raised). `skip`: a handoff or relay notice already covers it; nothing is shown, the stop is marked as seen."""
    global _pending
    _pending = None
    try:
        if me not in OTHER or os.environ.get("CCX_ROLE") == "subagent" or _inside_other(me) or not on(p):
            return ""
        text = notice(me, list(dict.fromkeys(x.resolve() for x in folders if x)), p)
        return "" if skip else text
    except hookbudget.Exhausted:
        raise
    except _Late:
        return ""
    except Exception as e:  # noqa: BLE001 — never break session start
        _pending = None
        hooktimeout.note(e, "takeover notice")
        return ""
