"""Claude Code's part of the takeover notice (#1201): its sessions for a folder and where the last turn stands. The
shared flow is ccx/takeover.py; this file only reads Claude Code's files.

Files: `<claude home>/projects/<folder>/<session id>.jsonl`. Records: user / assistant, `tool_use` blocks, an assistant
record with `isApiErrorMessage` for an API error (usage limit included), "[Request interrupted by user" when the
person stopped it; `isSidechain` / `isMeta` / `isCompactSummary` records are not the conversation itself. A real
usage-limit record (counted read-only on local sessions, 2026-12-16) carries `isApiErrorMessage`, `error:
"rate_limit"` and `apiError`; other API errors seen: `server_error`, `authentication_failed`, `unknown`."""
from __future__ import annotations

import time
from pathlib import Path

from .. import takeover as tk

MAX_FILES = 20              # files looked at before giving up (as many again among those opened further up)
HEAD = 64 * 1024            # bytes of a file's start read to tell a delegated session
# what counts as work: changing files or running commands (or a sub-agent doing that); reading does not
WORK = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "Task", "Agent"}
CHANGES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}       # those that name the file they change
ASK = {"AskUserQuestion", "ExitPlanMode"}
PARENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")   # set for a process Claude Code started (its Bash tool)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _main_here(f: Path, here) -> str:
    """The folder f was opened in, when it is a main session begun in exactly one of these; "" otherwise. From its
    first HEAD bytes: the first record's `cwd` must be one of them (the folder name Claude Code files it under is
    lossy: `a-b` and `a/b` share one; no `cwd` in those bytes: not counted), and no program started it: `entrypoint`
    does not begin with "sdk-" (what `claude -p` and the Agent SDK write; a window a person opened says "cli",
    "claude-desktop" and the like) and its first real user turn does not begin with ccx's own mark."""
    from ..transcript import _resolved, _user_text
    try:
        with open(f, "rb") as fh:
            lines = tk.split_lines(fh.read(HEAD).decode("utf-8", "replace"))
    except OSError:
        return ""
    opened = ""
    for line in lines:
        e = tk.parse_line(line)
        if not isinstance(e, dict):
            continue
        if str(e.get("entrypoint") or "").startswith("sdk-"):
            return ""
        if not opened and isinstance(e.get("cwd"), str) and e["cwd"]:
            opened = _resolved(e["cwd"])
            if opened not in here:
                return ""
        if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        text = _user_text(_text(msg.get("content")))
        if text:
            return "" if tk.started_by_ccx(text) else opened
    return opened


def find(folders: list[Path], deadline: float, skip=frozenset(), above=()):
    from ..config import claude_home
    from ..transcript import _resolved, claude_project_dirs
    here = {_resolved(x): x for x in (*above, *folders)}
    files, home, now = [], claude_home(), time.time()
    for group in (folders, above):                      # apart: a busy folder further up does not crowd this one out
        dirs = dict.fromkeys(d for x in group for d in claude_project_dirs(x, home))
        files += tk.recent_files((e for d in dirs for e in tk.jsonl_entries(d)), "", now)[:MAX_FILES]
    for mtime, size, f in sorted(dict.fromkeys(files), key=lambda x: x[0], reverse=True):
        tk.check(deadline)
        opened = "" if f.stem in skip else _main_here(f, here)
        if opened:
            yield f, f.stem, mtime, size, here[opened]


def state(lines: list[str], st: dict | None = None) -> dict:
    from ..transcript import _user_text
    st = st or tk.blank()
    for line in lines:
        e = tk.parse_line(line)
        if not isinstance(e, dict) or e.get("isSidechain") or e.get("isMeta") or e.get("isCompactSummary"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        content = msg.get("content")
        blocks = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
        cwd = e.get("cwd") if isinstance(e.get("cwd"), str) else ""
        if e.get("type") == "user":
            raw = _text(content)
            if "[Request interrupted by user" in raw:
                st.update(turn="interrupted", marks=True)
                tk.stamp(e, st)
                continue
            ask = _user_text(raw)
            if ask:
                tk.begin(st, ask=ask, key=str(e.get("uuid") or e.get("timestamp") or ""))
                tk.stamp(e, st)
            elif any(c.get("type") == "tool_result" for c in blocks) and st["turn"] == "asking":
                st["turn"] = "open"                     # the person answered; the agent goes on
                tk.stamp(e, st)
        elif e.get("type") == "assistant":
            st["marks"] = True
            tk.stamp(e, st)
            text = _text(content)
            uses = [str(c.get("name") or "") for c in blocks if c.get("type") == "tool_use"]
            if e.get("isApiErrorMessage"):               # before "text only = done": an API error is text only too
                quota = e.get("error") == "rate_limit" or tk.looks_like_quota(text)   # `error`: seen for real
                st.update(turn="stopped", why="quota" if quota else "error")
            elif uses:
                st["work"] = st["work"] or any(u in WORK or u.endswith("apply_patch") for u in uses)
                st["turn"] = "asking" if uses[-1] in ASK else "open"
                tk.changed(st, (c["input"].get("file_path") or c["input"].get("notebook_path") for c in blocks
                                if c.get("name") in CHANGES and isinstance(c.get("input"), dict)))
            elif text.strip():
                st["turn"] = "done"
        st["cwd"] = cwd or st["cwd"]                    # after `begin`, which keeps the folder of the turn before
    return st


def _prompt(line: bytes) -> bool:
    """Is this line a request the person typed (what `state` takes as a turn's start)?"""
    from ..transcript import _user_text
    if b'"tool_result"' in line:
        return False
    e = tk.parse_line(line.decode("utf-8", "replace"))
    if not isinstance(e, dict) or e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain") \
            or e.get("isCompactSummary"):
        return False
    msg = e.get("message") if isinstance(e.get("message"), dict) else {}
    raw = _text(msg.get("content"))
    return "[Request interrupted by user" not in raw and bool(_user_text(raw))


def _work_line(line: bytes) -> bool:
    e = tk.parse_line(line.decode("utf-8", "replace"))
    return isinstance(e, dict) and e.get("type") == "assistant" and state([line.decode("utf-8", "replace")])["work"]


def read(f: Path, size: int, deadline: float) -> dict:
    """Its last GLANCE bytes when they show the last turn over; else `_read` of the last TAIL bytes, and of LONG_TAIL
    when those hold only requests that did no work."""
    with open(f, "rb") as fh:
        st = state(tk.tail(fh, size, tk.GLANCE)[1])
        if tk.settled(st):
            return st
        st = _read(fh, size, deadline, tk.TAIL)
        if tk.looks_back(st) and size > tk.TAIL:
            st = _read(fh, size, deadline, tk.LONG_TAIL)
    return tk.settle(st)


def _read(fh, size: int, deadline: float, length: int) -> dict:
    """The file's last `length` bytes; when they hold no request and the turn is not already settled (finished, waiting
    on the person, stopped by them), the last request further back (at most SCAN), for the quote and the turn's key,
    and whether the turn did any work between that request and the tail."""
    start, lines = tk.tail(fh, size, length)
    st = state(lines)
    if start and not st["ask"] and st["turn"] in (None, "open", "stopped"):
        at = tk.rfind_back(fh, start, deadline, (b'"user"',), _prompt)
        if at is not None:
            end = min(at + tk.WINDOW, start)
            first = state(tk.lines_between(fh, at, end, True))
            if first["ask"]:
                work, files = st["work"] or first["work"], st["files"]
                if st["turn"] is None and first["turn"] is not None:
                    st = state(lines, dict(first))
                st.update(ask=first["ask"], key=first["key"], work=work or st["work"], files=first["files"],
                          cwd=st["cwd"] or first["cwd"], before=first["before"], unseen=first["unseen"])
                tk.changed(st, files)
                if not st["work"] and st["turn"] in ("open", "stopped") and end < start:
                    st["work"] = tk.rfind_back(fh, start, deadline, (b'"tool_use"',), _work_line,
                                               floor=at) is not None   # a line start; `end` may cut one
    return st


READER = tk.Reader(find=find, read=read, parent_env=PARENT_ENV)
