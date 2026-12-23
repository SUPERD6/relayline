"""Antigravity's own conversation logs, read only (#1220): for the takeover notice (#1201) and for
`ccx handoff --from-transcript antigravity`. EXPERIMENTAL: written from record shapes, never from a real stop.

Where: every hook's input carries `transcriptPath`, `<app data>/brain/<conversationId>/.system_generated/logs/
transcript.jsonl`, which Antigravity's hooks page calls the conversation's persistent log (antigravity.google/docs/
hooks, checked 2026-12-22; app data is `~/.gemini/antigravity` for the app, `antigravity-cli` for the CLI). Which
conversation belongs to which folder comes from the same summary index the `ccx now` card reads
(`conversation_summaries.db`, `workspace_uris`); the logs themselves name no folder.

Shape (counted read-only on one machine's logs, 2026-12-22: types, keys and tool names, no content kept): one JSON
object a line with `type`, `status`, `source`, `step_index`, `created_at` (ISO, Z) and, by type,
  USER_INPUT        `content`: the person's message inside `<USER_REQUEST>...</USER_REQUEST>`, then metadata blocks;
  PLANNER_RESPONSE  the model's step: `content` (its words, may be absent) and `tool_calls` [{name, args}];
  GENERIC           a tool's result; `status` ERROR with `error` (a string) when it failed;
  SYSTEM_MESSAGE / CHECKPOINT: not the conversation itself.
Tools that change things: `edit_file` / `write_file` (args `Path`), `run_command` (`CommandLine`).

What it can tell: a turn whose last step is the model's words with no tool call is finished; any other turn that did
work has no finish mark, so the notice is the read-only "may still be running, ask first" one, never "stopped" (no stop
record has been seen). Not told apart yet: a turn waiting on the person's approval, and one the person cancelled; both
read as unfinished. Not known: the variables Antigravity sets for a command it runs (no `parent_env`), and the words
of a usage-limit stop (an error reading like one is said). Checked read-only on that machine's 51 logs (2026-12-22,
counts only): 42 were judged finished (33) or without work (9), so nothing is said; the 9 judged unfinished were all
ccx's own runs, which `find` leaves out."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .. import takeover as tk
from . import now_sessions as ns

MAX_ROWS = 20                       # conversations of this folder looked at, newest first
HEAD = 64 * 1024                    # bytes of a log's start read to tell a conversation ccx started
WORK = {"edit_file", "write_file", "run_command", "invoke_subagent"}
FILES = {"edit_file", "write_file"}
_REQUEST = re.compile(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>")
_BLOCK = re.compile(r"<([A-Z_]+)>[\s\S]*?</\1>")


def request(content) -> str:
    """The person's own words in a USER_INPUT record: the USER_REQUEST block, else the text without the tagged
    blocks Antigravity adds (settings changes, metadata)."""
    if not isinstance(content, str):
        return ""
    m = _REQUEST.search(content)
    return (m.group(1) if m else _BLOCK.sub("", content)).strip()


def _log(store: str, cid: str) -> Path:
    return ns._agy_home() / store / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"


def conversations(folders, since: float) -> list[tuple[float, int, Path, str, Path]]:
    """(mtime, size, log, conversation id, which of `folders`) of the main conversations opened in these folders
    whose log changed since `since`, newest first. Sub-conversations (a parent id) are left out; an index that cannot
    be read hides only itself."""
    here = {Path(x).resolve(): x for x in folders}
    out = []
    for store in ns.AGY_STORES:
        db = ns._agy_home() / store / "conversation_summaries.db"
        if not db.is_file():
            continue
        try:
            con = ns._agy_open(db)
            try:
                rows = con.execute("SELECT conversation_id, workspace_uris, parent_conversation_id "
                                   "FROM conversation_summaries").fetchall()
            finally:
                con.close()
        except Exception:  # noqa: BLE001 — a damaged or changed index hides only itself
            continue
        for cid, uris, parent in rows:
            if parent or not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", cid):
                continue
            try:                                        # one damaged row hides only itself
                opened = next((here[Path(f).resolve()] for f in ns._agy_folders(uris) if ns._here(f, here)), None)
                if opened is None:
                    continue
                f = _log(store, cid)
                st = f.stat()
            except (OSError, ValueError, TypeError, RuntimeError):
                continue
            if st.st_mtime >= since:
                out.append((st.st_mtime, st.st_size, f, cid, opened))
    return sorted(out, key=lambda x: x[0], reverse=True)


def _records(text: str) -> list[dict]:
    return [e for e in (tk.parse_line(x) for x in tk.split_lines(text)) if isinstance(e, dict)]


def _started_by_ccx(f: Path) -> bool:
    """Its first request begins with ccx's own mark: a conversation ccx started, not the person's."""
    try:
        with open(f, "rb") as fh:
            head = fh.read(HEAD).decode("utf-8", "replace")
    except OSError:
        return True
    for e in _records(head):
        if e.get("type") == "USER_INPUT":
            return tk.started_by_ccx(request(e.get("content")))
    return False


def find(folders: list[Path], deadline: float, skip=frozenset(), above=()):
    for mtime, size, f, cid, opened in conversations((*folders, *above), time.time() - tk.MAX_AGE_S)[:MAX_ROWS]:
        tk.check(deadline)
        if cid not in skip and not _started_by_ccx(f):
            yield f, cid, mtime, size, opened


def _calls(e: dict) -> list[str]:
    return [str(c.get("name") or "") for c in e.get("tool_calls") or [] if isinstance(c, dict)]


def state(lines: list[str], st: dict | None = None) -> dict:
    st = st or tk.blank()
    for e in _records("\n".join(lines)):
        kind, at = e.get("type"), e.get("created_at")
        if isinstance(at, str) and at:
            st["at"] = at
        if kind == "USER_INPUT":
            ask = request(e.get("content"))
            if ask:
                tk.begin(st, ask=ask, key=f"{e.get('step_index')}|{e.get('created_at') or ''}")
        elif kind == "PLANNER_RESPONSE":
            st["marks"] = True
            st["why"] = ""                              # the model went on: an earlier tool error was not where it ended
            calls = _calls(e)
            if calls:
                st["work"] = st["work"] or any(c in WORK for c in calls)
                st["turn"] = "open"
                _where(st, e)
            elif e.get("status") == "DONE" and str(e.get("content") or "").strip():
                st["turn"] = "done"
        elif kind == "GENERIC" and st["turn"] == "open":
            # a tool came back; the agent goes on, or was cut off. A tool's error is not a stop (the model usually
            # goes on), so no turn here is ever taken as stopped: with no finish mark it may still be running, and the
            # notice says so. An error that reads like a usage limit is said ("its usage limit was full") only while it
            # is the last thing written: a command's output can say "quota" and the model then goes on.
            if e.get("status") == "ERROR":
                err = e.get("error") if isinstance(e.get("error"), str) else json.dumps(e.get("error"))
                st["why"] = "quota" if tk.looks_like_quota(err) else st["why"]
    return st


def _where(st: dict, e: dict) -> None:
    """The files a step changed and the folder its command ran in (`Cwd`, when the log gives one)."""
    for c in e.get("tool_calls") or []:
        args = c.get("args") if isinstance(c, dict) else None
        if not isinstance(args, dict):
            continue
        if c.get("name") in FILES:
            tk.changed(st, (args.get("Path"),))
        elif isinstance(args.get("Cwd"), str) and args["Cwd"]:
            st["cwd"] = args["Cwd"]


def _prompt(line: bytes) -> bool:
    e = tk.parse_line(line.decode("utf-8", "replace"))
    return isinstance(e, dict) and e.get("type") == "USER_INPUT" and bool(request(e.get("content")))


def _work_line(line: bytes) -> bool:
    e = tk.parse_line(line.decode("utf-8", "replace"))
    return isinstance(e, dict) and e.get("type") == "PLANNER_RESPONSE" and any(c in WORK for c in _calls(e))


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
    """The log's last `length` bytes; with no request in them and the turn not settled, the last request further back
    (at most SCAN) for the quote and the turn's key, and whether work was done in between."""
    start, lines = tk.tail(fh, size, length)
    st = state(lines)
    if start and not st["ask"] and st["turn"] in (None, "open"):
        at = tk.rfind_back(fh, start, deadline, (b'"USER_INPUT"',), _prompt)
        if at is not None:
            end = min(at + tk.WINDOW, start)
            first = state(tk.lines_between(fh, at, end, True))
            if first["ask"]:
                work, files = st["work"] or first["work"], st["files"]
                st = state(lines, dict(first)) if st["turn"] is None else st
                st.update(ask=first["ask"], key=first["key"], work=st["work"] or work, files=first["files"],
                          cwd=st["cwd"] or first["cwd"], before=first["before"], unseen=first["unseen"])
                tk.changed(st, files)
                if not st["work"] and st["turn"] == "open" and end < start:
                    st["work"] = tk.rfind_back(fh, start, deadline, (b'"PLANNER_RESPONSE"',), _work_line,
                                               floor=at) is not None
    return st


READER = tk.Reader(find=find, read=read)


# ------------------------------------------------------------------ `ccx handoff --from-transcript antigravity`
def find_session(root: Path, exclude: set[str], session: str | None = None, **_) -> Path | None:
    """The newest main conversation in this folder, or the one named `session` (any age, whichever folder it was
    opened in, as for the others)."""
    if session:
        ok = re.fullmatch(r"[A-Za-z0-9_-]+", session)
        return next((f for f in (_log(s, session) for s in ns.AGY_STORES) if f.is_file()), None) if ok else None
    return next((f for _, _, f, cid, _ in conversations([root], time.time() - 30 * 86400)
                 if cid not in exclude and not _started_by_ccx(f)), None)


def read_handoff(path: Path) -> dict:
    """The conversation in transcript.read_claude's shape: the person's messages, the model's last words, the files
    it wrote, commands that failed."""
    from ..transcript import redact
    d = {"agent": "antigravity", "users": [], "final": "", "plan": [], "files": [], "failed": [], "texts": [],
         "session": path.parent.parent.parent.name, "preference_users": []}
    last = ""                                           # the command of the latest tool call, if it ran one
    for e in _records(path.read_text(encoding="utf-8", errors="replace")):
        kind = e.get("type")
        if kind == "USER_INPUT":
            t = request(e.get("content"))
            if t:
                d["users"].append(t)
        elif kind == "PLANNER_RESPONSE":
            text = str(e.get("content") or "").strip()
            if text:
                d["final"] = text
                d["texts"].append(text)
            calls = [c for c in e.get("tool_calls") or [] if isinstance(c, dict) and isinstance(c.get("args"), dict)]
            last = ""                                   # a failure is a command's only when it is the step's one call
            for c in calls:
                if c.get("name") in FILES and isinstance(c["args"].get("Path"), str):
                    d["files"].append(c["args"]["Path"])
                elif c.get("name") == "run_command" and isinstance(c["args"].get("CommandLine"), str) \
                        and len(calls) == 1:
                    last = c["args"]["CommandLine"]
        elif kind == "GENERIC":                         # the result of the step just before
            if e.get("status") == "ERROR" and last:
                d["failed"].append({"cmd": last, "exit": "error", "out": redact(str(e.get("error") or ""))[-300:]})
            last = ""
    d["files"] = list(dict.fromkeys(d["files"]))
    return d


class _Handoff:
    find = staticmethod(find_session)
    read = staticmethod(read_handoff)


HANDOFF = _Handoff()
