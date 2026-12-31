"""Codex's part of the takeover notice (#1201): its sessions for a folder and where the last turn stands. The shared
flow is ccx/takeover.py; this file only reads Codex's files.

Files: `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl` (the day the session began), the first line's `cwd`.
Event names, checked against openai/codex main (codex-rs/protocol/src/protocol.rs, codex-rs/rollout/src/policy.rs,
2026-12-16): `task_started` / `task_complete` (aliases `turn_started` / `turn_complete`), `turn_aborted` with `reason`
interrupted | replaced | review_ended | budget_limited; `task_complete` and `turn_aborted` may carry `error`. A turn
cut off because Codex itself was closed is written `interrupted` too (`shutdown_session_runtime` in codex-rs/core/src/
session/handlers.rs, main, 2026-12-23), so that reason alone does not say that the person stopped it. `error`
events themselves are not written to the rollout. A real usage-limit stop (read-only count of local sessions,
2026-12-16, Codex Desktop): `task_complete` with `error` {message, codex_error_info: "usage_limit_exceeded"}, its
`turn_id`, and an empty `last_agent_message`; a full rate-limit window was always followed by that mark."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

from .. import takeover as tk
from . import codex_log
from .codex import RUN_VARS

FOLDER_DAYS = 30            # date folders (the day a session began) looked in: a resumed session stays in its own
MAX_HEADERS = 40            # first lines read before giving up
FIRST_LINE_MAX = 1 << 20    # bytes of a first line (session_meta carries the instructions); longer: not read
FIRST_CHUNK = 64 * 1024     # read in pieces of this size, stopping at the first newline
NOT_WORK = {"update_plan", "view_image", "web_search", "request_user_input", "list_mcp_resources",
            "list_mcp_resource_templates", "read_mcp_resource"}    # tool calls that change nothing
ASK = {"request_user_input"}
_PATCHED = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)
_STARTS = (b'"task_started"', b'"turn_started"')
_MARKS = (*_STARTS, b'"task_complete"', b'"turn_complete"', b'"turn_aborted"')
_WORK = (b'"function_call"', b'"custom_tool_call"', b'"local_shell_call"', b'"exec_command_end"', b'"patch_apply_end"',
         b'"CommandExecution"', b'"FileChange"')


def _files(home: Path, now: float, since: float | None = None) -> list[tuple[float, int, Path]]:
    """Sessions written in the last MAX_AGE_S (or after `since`), newest first, from the date folders of the last FOLDER_DAYS days."""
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
    return tk.recent_files((e for d in folders for e in tk.jsonl_entries(d)), "rollout-", now, since)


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


def _main(f: Path, here) -> tuple[str, str] | None:
    """(session id, the folder it was opened in) when f is a main (not ccx-run, not spawned) session begun in exactly
    one of these folders."""
    from ..transcript import _resolved
    from ..usage import codex_headless, codex_spawned
    try:
        meta = _first(f)
        opened = _resolved(meta.get("cwd"))
        if not meta or opened not in here:
            return None
        if codex_headless(meta) or codex_spawned(meta):
            return None
    except (OSError, ValueError, UnicodeError, AttributeError, TypeError, RecursionError):
        return None
    return str(meta.get("id") or meta.get("session_id") or ""), opened


def find(folders: list[Path], deadline: float, skip=frozenset(), above=(), every=False, since=None):
    from ..config import codex_home
    from ..transcript import _resolved
    here = {_resolved(x): x for x in (*above, *folders)}
    for mtime, size, f in _files(codex_home(), time.time(), since)[:None if every or since is not None else MAX_HEADERS]:
        tk.check(deadline)
        got = _main(f, here)
        if got is not None and got[0] not in skip:
            yield f, got[0], mtime, size, here[got[1]]


def state(lines: Iterable[str], st: dict | None = None) -> dict:
    from ..transcript import _user_text
    st = st or tk.blank()
    for line in lines:
        e = tk.parse_line(line)
        pl = e.get("payload") if isinstance(e, dict) else None
        if not isinstance(pl, dict):
            continue
        for key, on in codex_log.runs_on(e, st.setdefault("seen", {})).items():
            if not on:
                tk.over(st, key)
            elif key not in st["going"]:                # listed again and again: `now` is the turn that started it
                tk.started(st, key, "command", wakes=False)
        kind, typ = e.get("type"), pl.get("type")
        item = pl.get("item") if isinstance(pl.get("item"), dict) else {}
        if kind == "event_msg" and typ in ("task_started", "turn_started"):
            tk.begin(st, marks=True, final=None, full=False, named=True,
                     key=str(pl.get("turn_id") or e.get("timestamp") or ""))
        elif kind == "event_msg" and typ in ("task_complete", "turn_complete"):
            st["marks"] = True
            _name(st, pl)
            if pl.get("error"):
                st.update(turn="stopped", why=_why(pl["error"]))
            else:
                st.update(turn="done", final=pl.get("last_agent_message"))
        elif kind == "event_msg" and typ == "turn_aborted":
            st["marks"] = True
            _name(st, pl)
            if pl.get("reason") == "budget_limited":
                st.update(turn="stopped", why="quota")
            elif pl.get("reason") != "interrupted" and pl.get("error"):
                st.update(turn="stopped", why=_why(pl["error"]))
            elif pl.get("reason") == "interrupted":     # the person stopped it, or Codex was closed: not told apart
                if st["turn"] != "asking":              # closed while it waited on the person: still waiting
                    st.update(turn="open", why="cut")
            else:                                       # another turn replaced it, a review ended
                st["turn"] = "interrupted"
        elif kind == "event_msg" and codex_log.token_count(pl):
            st["full"] = _rate_full(codex_log.rate_windows(pl))
        elif kind == "event_msg" and typ in ("patch_apply_end", "exec_command_end"):
            st["work"] = True
            _where(st, pl)
        elif kind == "event_msg" and typ == "item_completed" and item.get("type") in ("CommandExecution", "FileChange"):
            st["work"] = True
            _where(st, item)
        elif kind == "response_item" and typ in ("function_call", "custom_tool_call", "local_shell_call"):
            name = str(pl.get("name") or "")
            st["work"] = st["work"] or name not in NOT_WORK
            named = _where(st, pl)
            if name not in NOT_WORK and name != "apply_patch":
                said = pl.get("arguments") or pl.get("input") or pl.get("action") or ""
                tk.ran_in(st, named, str(said))
                tk.did(st, named, said if isinstance(said, str) else json.dumps(said))
            elif name == "apply_patch":
                if named or not _PATCHED.search(str(pl.get("arguments") or pl.get("input")).replace("\\n", "\n")):
                    tk.did(st, named, "" if named else None)
            if name in ASK and st["turn"] == "open":
                st["turn"] = "asking"
        elif kind == "response_item" and typ in ("function_call_output", "custom_tool_call_output"):
            if st["turn"] == "asking":
                st["turn"] = "open"
        else:
            raw, history = None, kind == "response_item"
            if kind == "event_msg" and typ == "user_message":
                raw = pl.get("message")
            elif kind == "event_msg" and typ == "item_completed" and item.get("type") == "UserMessage":
                raw = "".join(str(c.get("text") or "") for c in item.get("content") or [] if isinstance(c, dict))
            elif kind == "response_item" and typ == "message" and pl.get("role") == "user":
                raw = "".join(str(c.get("text") or "") for c in pl.get("content") or [] if isinstance(c, dict))
            ask = _user_text(raw, history) if isinstance(raw, str) else None
            if ask and st["turn"] in ("open", "asking") and st["why"] != "cut":
                st["ask"] = ask
            elif ask:                                   # a turn begun by a message alone gets its own key
                tk.begin(st, ask=ask, full=False, named=False, key=tk.digest(f"{st['key']}|{ask}"),
                         gap=not st["begun"])           # it may be a word put in midway through a turn read in part
            elif (folder := codex_log.turn_folder(e)) is not None:
                st["cwd"] = st["base"] = folder
                st["reads"] = codex_log.turn_only_reads(e)
            else:
                continue
        if isinstance(e, dict):
            tk.stamp(e, st)
    if st["turn"] == "open" and st["full"] and not st["why"]:
        st["why"] = "quota"        # no finish mark is never "stopped": the notice only says the window was full
    return st


def _name(st: dict, pl: dict) -> None:
    """The turn's key from its end mark, when its start mark (which names the same turn) was not read."""
    if not st.get("named"):
        st["key"] = str(pl.get("turn_id") or st["key"])


def _where(st: dict, d: dict) -> str:
    """Note the files a call or its result names as changed, and the folder a command ran in; -> that folder, "" when
    it names none."""
    if isinstance(d.get("changes"), dict):
        tk.changed(st, d["changes"])
    args = d.get("arguments") or d.get("input") or d.get("action")
    if isinstance(args, str) and args.lstrip().startswith("{"):
        args = tk.parse_line(args) or args
    for text in (args, *(args.values() if isinstance(args, dict) else ())):
        for x in text if isinstance(text, list) else (text,):
            if isinstance(x, str) and "*** " in x:
                tk.changed(st, (m.strip() for m in _PATCHED.findall(x)))
    named = ""
    for src in (d, args if isinstance(args, dict) else {}):
        cwd = src.get("workdir") or src.get("cwd") or src.get("working_directory")
        if isinstance(cwd, str) and cwd:                # from the turn's own folder, not the last command's
            st["cwd"] = named = str(Path(st["base"], cwd))
    return named


def _rate_full(windows: list | None) -> bool:
    for _, used, *_ in windows or ():
        try:
            if float(used) >= 100:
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


def _begins(line: bytes) -> bool:
    return state([line.decode("utf-8", "replace")])["begun"]


def read(f: Path, size: int, deadline: float) -> dict:
    with open(f, "rb") as fh:
        return tk.last_turn(fh, size, deadline, state, lambda end: _read(f, fh, end, deadline))


def _read(f: Path, fh, size: int, deadline: float) -> tuple[dict, int | None]:
    """(where the last turn stands of a file `size` bytes long, where the earliest turn it read begins), from the
    last TAIL bytes. When they hold no turn mark, or end a turn whose start (and request) they do not hold, the last
    mark further back (at most SCAN); when that turn shows no work in what was read, a search for work between its
    start and the tail."""
    begin, lines = tk.tail(fh, size)
    start, st = begin, state(lines)
    has_start = any(_start_mark(x.encode("utf-8")) for x in lines if '"task_started"' in x or '"turn_started"' in x)
    # its end (or its middle) here, its start and request before: look for the start. A turn whose start is
    # here but no request (a compaction, a picture only) is whole in the tail already.
    cut = st["marks"] and not has_start and not st["ask"] and st["turn"] in ("open", "stopped", "asking")
    if start and (cut or not st["marks"]):
        at = tk.rfind_back(fh, start, deadline, _STARTS if cut else _MARKS, _start_mark if cut else _any_mark)
        if at is not None:
            begin = max(0, at - tk.WINDOW)
            st = state(tk.lines_between(fh, begin, at, begin == 0))
            st = state(tk.whole_lines(fh, at, start, deadline), st)
            gap = fh.tell() < start
            st = {**state(lines, st), "gap": gap or st["gap"]}
            if not st["work"] and st["turn"] in ("open", "stopped", "asking"):
                st["work"] = tk.rfind_back(fh, start, deadline, _WORK, _work_line, floor=at) is not None
        elif cut:
            st["gap"] = True
        elif start > tk.SCAN and st["work"] and st["turn"] is None:
            # the search stopped at SCAN, not at the file's start: one turn longer than SCAN, still going
            st.update(turn="open", marks=True, key=tk.digest(f.name), gap=True)
    if not tk.looks_back(st):
        return st, None
    return st, tk.find_on(fh, begin, size, (*_STARTS, b'"user_message"', b'"UserMessage"', b'"role"'), _begins)


READER = tk.Reader(find=find, read=read, parent_env=RUN_VARS, state=state)
