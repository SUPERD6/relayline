"""Codex's part of the takeover notice (#1201): its sessions for a folder and where the last turn stands. The shared
flow is ccx/takeover.py; this file only reads Codex's files.

Files: `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl` (the day the session began), the first line's `cwd`.
Event names, checked against openai/codex main (codex-rs/protocol/src/protocol.rs, codex-rs/rollout/src/policy.rs,
2026-12-16): `task_started` / `task_complete` (aliases `turn_started` / `turn_complete`), `turn_aborted` with `reason`
interrupted | replaced | review_ended | budget_limited; `task_complete` and `turn_aborted` may carry `error`; `error`
events themselves are not written to the rollout. A real usage-limit stop (read-only count of local sessions,
2026-12-16, Codex Desktop): `task_complete` with `error` {message, codex_error_info: "usage_limit_exceeded"}, its
`turn_id`, and an empty `last_agent_message`; a full rate-limit window was always followed by that mark."""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from pathlib import Path

from .. import takeover as tk
from ..commands.common import CODEX_RUN_VARS

FOLDER_DAYS = 30            # date folders (the day a session began) looked in: a resumed session stays in its own
MAX_HEADERS = 40            # first lines read before giving up
FIRST_LINE_MAX = 1 << 20    # bytes of a first line (session_meta carries the instructions); longer: not read
FIRST_CHUNK = 64 * 1024     # read in pieces of this size, stopping at the first newline
NOT_WORK = {"update_plan", "view_image", "web_search", "request_user_input", "list_mcp_resources",
            "list_mcp_resource_templates", "read_mcp_resource"}    # tool calls that change nothing
ASK = {"request_user_input"}
_STARTS = (b'"task_started"', b'"turn_started"')
_MARKS = (*_STARTS, b'"task_complete"', b'"turn_complete"', b'"turn_aborted"')
_WORK = (b'"function_call"', b'"custom_tool_call"', b'"local_shell_call"', b'"exec_command_end"', b'"patch_apply_end"',
         b'"CommandExecution"', b'"FileChange"')


def _files(home: Path, now: float) -> list[tuple[float, int, Path]]:
    """Sessions written in the last MAX_AGE_S, newest first, from the date folders of the last FOLDER_DAYS days."""
    base = home / "sessions"
    first = date.fromtimestamp(now) - timedelta(days=FOLDER_DAYS)
    folders = [base]                                   # a flat layout: files right under sessions/
    for y in tk.subdirs(base):
        if not (y.name.isdigit() and int(y.name) >= first.year):
            continue
        for m in tk.subdirs(y):
            if not (m.name.isdigit() and (int(y.name), int(m.name)) >= (first.year, first.month)):
                continue
            for d in tk.subdirs(m):
                try:
                    if date(int(y.name), int(m.name), int(d.name)) >= first:
                        folders.append(d)
                except ValueError:
                    continue
    return tk.recent_files((e for d in folders for e in tk.jsonl_entries(d)), "rollout-", now)


def _first(f: Path) -> dict:
    """The first line's payload, read up to FIRST_LINE_MAX bytes; {} when it is longer or not JSON."""
    data, nl = b"", -1
    with open(f, "rb") as fh:
        while nl < 0 and len(data) <= FIRST_LINE_MAX:
            piece = fh.read(FIRST_CHUNK)
            if not piece:
                break
            nl = piece.find(b"\n")
            if nl >= 0:
                nl += len(data)
            data += piece
    if nl < 0 and len(data) > FIRST_LINE_MAX:
        return {}
    e = tk.parse_line(data[:nl if nl >= 0 else len(data)].decode("utf-8", "replace"))
    pl = e.get("payload") if isinstance(e, dict) else None
    return pl if isinstance(pl, dict) else {}


def _main(f: Path, here: set[str]) -> str | None:
    """The session id when f is a main (not ccx-run, not spawned) session begun in exactly one of these folders."""
    from ..transcript import _resolved
    from ..usage import codex_parent
    try:
        meta = _first(f)
        if not meta or _resolved(meta.get("cwd")) not in here:
            return None
        if meta.get("originator") == "codex_exec" or codex_parent(meta):
            return None
    except (OSError, ValueError, UnicodeError, AttributeError, TypeError, RecursionError):
        return None
    return str(meta.get("id") or meta.get("session_id") or "")


def find(folders: list[Path], deadline: float, skip=frozenset()) -> tuple[Path, str, float, int] | None:
    from ..config import codex_home
    from ..transcript import _resolved
    here = {_resolved(x) for x in folders}
    for mtime, size, f in _files(codex_home(), time.time())[:MAX_HEADERS]:
        tk.check(deadline)
        sid = _main(f, here)
        if sid is not None and sid not in skip:
            return f, sid, mtime, size
    return None


def state(lines: list[str], st: dict | None = None) -> dict:
    from ..transcript import _user_text
    st = st or tk.blank()
    for line in lines:
        e = tk.parse_line(line)
        pl = e.get("payload") if isinstance(e, dict) else None
        if not isinstance(pl, dict):
            continue
        kind, typ = e.get("type"), pl.get("type")
        item = pl.get("item") if isinstance(pl.get("item"), dict) else {}
        if kind == "event_msg" and typ in ("task_started", "turn_started"):
            st.update(turn="open", work=False, marks=True, final=None, ask="", full=False,
                      key=str(pl.get("turn_id") or e.get("timestamp") or ""))
        elif kind == "event_msg" and typ in ("task_complete", "turn_complete"):
            st["marks"] = True
            st["key"] = st["key"] or str(pl.get("turn_id") or "")
            if pl.get("error"):
                st.update(turn="stopped", why=_why(pl["error"]))
            else:
                st.update(turn="done", final=pl.get("last_agent_message"))
        elif kind == "event_msg" and typ == "turn_aborted":
            st["marks"] = True
            st["key"] = st["key"] or str(pl.get("turn_id") or "")
            if pl.get("reason") == "budget_limited":
                st.update(turn="stopped", why="quota")
            elif pl.get("reason") != "interrupted" and pl.get("error"):
                st.update(turn="stopped", why=_why(pl["error"]))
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
            st["work"] = st["work"] or name not in NOT_WORK
            if name in ASK and st["turn"] == "open":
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
                if st["turn"] not in ("open", "asking"):    # a turn begun by a message alone gets its own key
                    st.update(turn="open", work=False, full=False, key=tk.digest(f"{st['key']}|{ask}"))
            else:
                continue
        if isinstance(e, dict):
            tk.stamp(e, st)
    if st["turn"] == "open" and st["full"]:
        st["why"] = "quota"        # no finish mark is never "stopped": the notice only says the window was full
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


def _why(err) -> str:
    info = err[:2000] if isinstance(err, str) else json.dumps(err, ensure_ascii=False, default=str)[:2000]
    return "quota" if re.search(r"usage_limit|spend_limit|budget_limit", info) or tk.looks_like_quota(info) else "error"


def _mark(types):
    def wanted(line: bytes) -> bool:
        e = tk.parse_line(line.decode("utf-8", "replace"))
        pl = e.get("payload") if isinstance(e, dict) else None
        return isinstance(pl, dict) and e.get("type") == "event_msg" and pl.get("type") in types
    return wanted


_any_mark = _mark(("task_started", "turn_started", "task_complete", "turn_complete", "turn_aborted"))
_start_mark = _mark(("task_started", "turn_started"))


def _work_line(line: bytes) -> bool:
    return state([line.decode("utf-8", "replace")])["work"]


def read(f: Path, size: int, deadline: float) -> dict:
    """The file's last TAIL bytes. When they hold no turn mark, or end a turn whose start (and request) they do
    not hold, the last mark further back (at most SCAN); when that turn shows no work in what was read, a search for
    work between its start and the tail."""
    with open(f, "rb") as fh:
        start, lines = tk.tail(fh, size)
        st = state(lines)
        if not start:
            return st
        has_start = any(_start_mark(x.encode("utf-8")) for x in lines if '"task_started"' in x or '"turn_started"' in x)
        # its end (or its middle) here, its start and request before: look for the start. A turn whose start is
        # here but no request (a compaction, a picture only) is whole in the tail already.
        cut = st["marks"] and not has_start and not st["ask"] and st["turn"] in ("open", "stopped")
        if st["marks"] and not cut:
            return st
        at = tk.rfind_back(fh, start, deadline, _STARTS if cut else _MARKS, _start_mark if cut else _any_mark)
        if at is not None:
            st = state(tk.lines_between(fh, max(0, at - tk.WINDOW), min(at + tk.WINDOW, start), at - tk.WINDOW <= 0))
            st = state(lines, st)
            if not st["work"] and st["turn"] in ("open", "stopped") and at + tk.WINDOW < start:
                st["work"] = tk.rfind_back(fh, start, deadline, _WORK, _work_line, floor=at) is not None
        elif not cut and start > tk.SCAN and st["work"] and st["turn"] is None:
            # the search stopped at SCAN, not at the file's start: one turn longer than SCAN, still going
            st.update(turn="open", marks=True, key=tk.digest(f.name))
        return st


READER = tk.Reader(find=find, read=read, parent_env=CODEX_RUN_VARS)
