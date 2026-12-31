"""Claude Code's part of the takeover notice (#1201): its sessions for a folder and where the last turn stands. The
shared flow is ccx/takeover.py; this file only reads Claude Code's files.

Files: `<claude home>/projects/<folder>/<session id>.jsonl`. Records: user / assistant, `tool_use` blocks, an assistant
record with `isApiErrorMessage` for an API error (usage limit included), "[Request interrupted by user" when the
person stopped it; `isSidechain` / `isMeta` / `isCompactSummary` records are not the conversation itself. A real
usage-limit record (counted read-only on local sessions, 2026-12-16) carries `isApiErrorMessage`, `error:
"rate_limit"` and `apiError`; other API errors seen: `server_error`, `authentication_failed`, `unknown`."""
from __future__ import annotations

import os
import re
import time
from collections.abc import Iterable
from pathlib import Path

from .. import takeover as tk

MAX_FILES = 20              # files looked at before giving up (as many again among those opened further up)
# what counts as work: changing files or running commands (or a sub-agent doing that); reading does not
WORK = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell", "Task", "Agent"}
_WORK = (*(f'"{x}"'.encode() for x in sorted(WORK)), b'apply_patch"')     # a line without one is not parsed
NO_REPLY = "No response requested."      # written by Claude Code itself when it reopens a cut-off session: not a finish
CHANGES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}       # those that name the file they change
_CD = re.compile(r"""\s*(?:cd|Set-Location)\s+(?:/d\s+|-(?:Literal)?Path\s+)?("[^"]+"|'[^']+'|[^\s;&|]+)""", re.I)
ASK = {"AskUserQuestion", "ExitPlanMode"}
PLAN = {"EnterPlanMode": True, "ExitPlanMode": None}    # allowed -> whether it can only read from then on (None: not told)
PARENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")   # set for a process Claude Code started (its Bash tool)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _went(command) -> str:
    """The folder a command first goes to (`cd <folder> && ...`), as written: the log's `cwd` does not follow it."""
    m = _CD.match(command) if isinstance(command, str) else None
    to = m[1].strip("\"'") if m else ""
    return re.sub(r"^/([A-Za-z])(?=/|$)", r"\1:/", to) if os.name == "nt" else to      # Git Bash writes D:\x as /d/x


def _read_at(args: dict) -> str:
    return os.path.dirname(str(args.get("file_path") or ""))


# the tools that say where a turn was at, besides CHANGES -> the folder, as written ("": where the session stood,
# which is where a sub-agent works too)
ABOUT = {**dict.fromkeys(("Bash", "PowerShell"), lambda x: _went(x.get("command"))),
         **dict.fromkeys(("Task", "Agent"), lambda x: ""), "Read": _read_at,
         **dict.fromkeys(("Grep", "Glob", "LS"), lambda x: str(x.get("path") or ""))}


def _head(f: Path, deadline: float):
    try:
        with open(f, "rb") as fh:
            yield from tk.whole_lines(fh, deadline=deadline)
    except OSError:
        return


def _main_here(f: Path, here, deadline: float = float("inf")) -> str:
    """The folder f was opened in, when it is a main session begun in exactly one of these; "" otherwise. From its first
    lines (`takeover.whole_lines`): the first record's `cwd` must be one of them (the folder name Claude Code files
    it under is lossy: `a-b` and `a/b` share one; no `cwd` in those lines: not counted), and no program started it:
    `entrypoint` does not begin with "sdk-" (what `claude -p` and the Agent SDK write; a window a person opened says
    "cli", "claude-desktop" and the like) and its first real user turn does not begin with ccx's own mark."""
    from ..transcript import _resolved, _user_text
    opened = ""
    for line in _head(f, deadline):
        e = tk.parse_line(line)
        if not isinstance(e, dict):
            continue
        if str(e.get("entrypoint") or "").startswith("sdk-"):
            return ""
        if not opened and isinstance(e.get("cwd"), str) and e["cwd"]:
            try:
                opened = _resolved(e["cwd"])
            except ValueError:                          # a damaged record hides only its own file
                return ""
            if opened not in here:
                return ""
        if e.get("type") != "user" or e.get("isMeta") or e.get("isSidechain"):
            continue
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        text = _user_text(_text(msg.get("content")))
        if text:
            return "" if tk.started_by_ccx(text) else opened
    return opened


def find(folders: list[Path], deadline: float, skip=frozenset(), above=(), every=False, since=None):
    from ..config import claude_home
    from ..transcript import _resolved, claude_project_dirs
    here = {_resolved(x): x for x in (*above, *folders)}
    files, home, now = [], claude_home(), time.time()
    for group in (folders, above):                      # apart: a busy folder further up does not crowd this one out
        dirs = dict.fromkeys(d for x in group for d in claude_project_dirs(x, home))
        files += tk.recent_files((e for d in dirs for e in tk.jsonl_entries(d)), "", now, since)[:None if every or since is not None else MAX_FILES]
    for mtime, size, f in sorted(dict.fromkeys(files), key=lambda x: x[0], reverse=True):
        tk.check(deadline)
        opened = "" if f.stem in skip else _main_here(f, here, deadline)
        if opened:
            yield f, f.stem, mtime, size, here[opened]


# What runs on by itself, and the end of it. Seen with the real program 2.1.357 and a made-up model (2026-12-23): a
# command in the background (asked for, or moved there at its time limit), a sub-agent, a monitor or a timer; when it
# ends, a user record with a `<task-notification>` that has a <status> (or, midway through a turn, an attachment)
# comes, and the model goes on with nobody asking. It is written as queued first ("enqueue"), and only so when the person or
# the app stopped it: that wakes nobody. Another that is queued has yet to wake the model, maybe after it ended the turn. A monitor's news has no <status>, nor has its end at its time
# limit: that is an event of one line in brackets, which the program knows by these words too. A session opened again is
# told of those that were lost ("stopped"), several of them in one record.
# A wakeup takes the place of the one before it, and goes off as an `isMeta` record with its prompt, as a job of
# CronCreate does (512 times in one machine's logs). Not seen, so read from the names in the program: "remote_launched",
# "teammate_spawned" (nor how those two end: they may be asked about for longer than needed).
_NOTE = re.compile(r"<task-notification>\s*((?:<task-id>[^<]+</task-id>\s*)+)([\s\S]*?)(?=<summary>|</task-notification>)"
                   r"(?:<summary>[^<]*</summary>\s*<event>(\[Monitor (?:expired|timed out|stopped)[^\n]*\])</event>\s*</task-notification>)?")
_END = re.compile(r"<status>(?:completed|failed|stopped|killed|cancell?ed|timed_out)</status>")
WAITS = (b'"backgroundTaskId"', b'_launched"', b'_spawned"', b'"resumedAgentId"', b'"persistent"', b'"scheduledFor"',
         b'"humanSchedule"')


def _went_off(st: dict, said: str, wakeup: bool) -> None:
    """A timer's prompt came, perhaps: that one is over (one of several alike), unless it repeats."""
    timers = {k: x for k, x in st["going"].items() if x["kind"] == "timer"}
    key = "wakeup" if wakeup else next((k for k, x in timers.items() if said and x["prompt"] == said), None)
    if key in timers:
        tk.woken(st)
        if not timers[key]["again"]:
            tk.over(st, key)


def _runs_on(st: dict, e: dict) -> None:
    more = e.get("attachment") if isinstance(e.get("attachment"), dict) else {}
    msg = e.get("message") if isinstance(e.get("message"), dict) else {}
    blocks = [c for c in msg["content"] if isinstance(c, dict)] if isinstance(msg.get("content"), list) else []
    if e.get("type") == "assistant":
        for c in blocks:
            if c.get("name") in ("ScheduleWakeup", "CronCreate", "CronDelete") and isinstance(c.get("input"), dict):
                st.setdefault("asked", {})[str(c.get("id"))] = str(c["input"].get("id" if c["name"] == "CronDelete" else "prompt") or "")
        return
    queued = e.get("type") == "queue-operation" and e.get("operation") == "enqueue"
    if queued or e.get("type") == "user" or more.get("type") == "queued_command":
        said = e.get("content") if queued else more.get("prompt") if more else msg.get("content")
        said = said if isinstance(said, str) else _text(said)
        if said.lstrip().startswith("<task-notification>"):
            for keys, head, expired in _NOTE.findall(said):
                if queued and "<status>stopped" not in head and "<status>killed" not in head:
                    continue
                for key in re.findall(r">([^<]+)</task-id>", keys) if expired or _END.search(head) else ():
                    tk.over(st, key)
                if "<status>stopped" not in head and "<status>killed" not in head:
                    tk.woken(st)
        elif e.get("isMeta") or more.get("isMeta"):     # what the person queued may read the same, and is not marked so
            if e.get("turnOrigin") == "scheduled":
                tk.woken(st)
            _went_off(st, said, e.get("wakeupSource") == "loop_wakeup")
    call = next((str(c.get("tool_use_id")) for c in blocks if c.get("type") == "tool_result"), "")
    asked, got = st.get("asked", {}).pop(call, ""), e.get("toolUseResult")
    if not isinstance(got, dict):                       # a text when it failed
        return
    task = got["task"] if isinstance(got.get("task"), dict) else {}
    if isinstance(got.get("backgroundTaskId"), str):
        tk.started(st, got["backgroundTaskId"], "command")
    elif str(got.get("status")).endswith(("_launched", "_spawned")):
        tk.started(st, str(got.get("agentId") or got.get("taskId") or got.get("agent_id") or call), "agent")
    elif isinstance(got.get("resumedAgentId"), str):
        tk.started(st, got["resumedAgentId"], "agent")
    elif "persistent" in got and isinstance(got.get("taskId"), str):
        tk.started(st, got["taskId"], "command")
    elif got.get("scheduledFor"):
        tk.started(st, "wakeup", "timer", again=False, prompt=asked)
    elif "scheduledFor" in got and got.get("stopped"):
        tk.over(st, "wakeup")
    elif got.get("humanSchedule") and got.get("id"):
        tk.started(st, str(got["id"]), "timer", again=bool(got.get("recurring")), prompt=asked)
    elif asked and got.get("id") == asked:              # CronDelete
        tk.over(st, asked)
    elif str(got.get("message")).startswith("Successfully "):               # stopped, by TaskStop or KillShell
        tk.over(st, str(got.get("task_id") or got.get("shell_id")))
    elif task.get("status") not in (None, "running", "pending"):            # seen to be over, by TaskOutput
        tk.over(st, str(task.get("task_id")))


def state(lines: Iterable[str], st: dict | None = None) -> dict:
    from ..transcript import _user_text
    st = st or tk.blank()
    for line in lines:
        e = tk.parse_line(line)
        if not isinstance(e, dict) or e.get("isSidechain"):
            continue
        _runs_on(st, e)
        if e.get("isMeta") or e.get("isCompactSummary"):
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
            st["command"] = "<command-name>" in raw
            for c in blocks:                            # let into the plan mode, or out of it (a "no" is an error)
                if c.get("type") == "tool_result" and not c.get("is_error") and c.get("tool_use_id") in st.get("plan", {}):
                    st["reads"] = st["plan"][c["tool_use_id"]]
            ask = _user_text(raw)
            if ask:
                tk.begin(st, ask=ask, key=str(e.get("uuid") or e.get("timestamp") or ""))
                # written with what the person sends (2.1.42); another mode asks, or not, but does not say "only read"
                st["reads"] = True if e.get("permissionMode") == "plan" else None
                tk.stamp(e, st)
            elif any(c.get("type") == "tool_result" for c in blocks) and st["turn"] == "asking":
                st["turn"] = "open"                     # the person answered; the agent goes on
                tk.stamp(e, st)
        elif e.get("type") == "assistant":
            st["marks"] = True
            st["command"] = bool(st.get("command") and e.get("isApiErrorMessage"))
            tk.stamp(e, st)
            text = _text(content)
            uses = [str(c.get("name") or "") for c in blocks if c.get("type") == "tool_use"]
            if e.get("isApiErrorMessage"):               # before "text only = done": an API error is text only too
                quota = e.get("error") == "rate_limit" or tk.looks_like_quota(text)   # `error`: seen for real
                if not (st["turn"] == "done" and st.get("command")):    # finished, then a slash command hit it:
                    # nothing was cut off. Words alone before it are no finish: the reply may have broken off there
                    st.update(turn="stopped", why="quota" if quota else "error")
            elif uses:
                st["work"] = st["work"] or any(u in WORK or u.endswith("apply_patch") for u in uses)
                st["turn"] = "asking" if uses[-1] in ASK else "open"
                st["plan"] = {**st.get("plan", {}), **{c.get("id"): PLAN[c["name"]] for c in blocks if c.get("name") in PLAN}}
                tk.changed(st, (c["input"].get("file_path") or c["input"].get("notebook_path") for c in blocks
                                if c.get("name") in CHANGES and isinstance(c.get("input"), dict)))
                if any(u not in ABOUT and u.endswith("apply_patch") for u in uses):
                    tk.did(st, "", None)
                for c in blocks:
                    if c.get("name") in ABOUT and isinstance(c.get("input"), dict):
                        tk.ran_in(st, os.path.join(cwd or st["cwd"], ABOUT[c["name"]](c["input"])),
                                  str(c["input"].get("command") or ""))
                    if c.get("name") in WORK - CHANGES:
                        told = c["input"] if isinstance(c.get("input"), dict) else {}
                        tk.did(st, cwd or st["cwd"], None if told.get("isolation") else
                               str(told.get("command") or told.get("prompt") or ""), "command" in told)
            elif text.strip() and not (text.strip() == NO_REPLY and msg.get("model") == "<synthetic>"):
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
    with open(f, "rb") as fh:
        return tk.last_turn(fh, size, deadline, state, lambda end: _read(fh, end, deadline), WAITS)


def _read(fh, size: int, deadline: float) -> tuple[dict, int | None]:
    """(where the last turn stands of a file `size` bytes long, where the earliest request it read begins), from the
    last TAIL bytes; when they hold no request and the turn is not over (finished, or stopped by the person), the
    last request further back (at most SCAN), for the quote and the turn's key, and whether the turn did any work
    between that request and the tail."""
    start, lines = tk.tail(fh, size)
    st = state(lines)
    if st["begun"]:
        return st, tk.find_on(fh, start, size, (b'"user"',), _prompt) if tk.looks_back(st) else None
    if not start or st["turn"] in ("done", "interrupted") and not tk.wakes(st):
        return st, None
    at = tk.rfind_back(fh, start, deadline, (b'"user"',), _prompt)
    if at is None:
        return {**st, "gap": True}, None
    st = state(tk.whole_lines(fh, at, start, deadline))
    gap = fh.tell() < start
    st = {**state(lines, st), "gap": gap or st["gap"]}
    if not st["work"]:
        st["work"] = tk.rfind_back(fh, start, deadline, _WORK, _work_line, floor=at) is not None
    return st, at


READER = tk.Reader(find=find, read=read, parent_env=PARENT_ENV, state=state)
