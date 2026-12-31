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
Tools that change things: `edit_file` / `write_file` (args `Path`), `run_command` (`CommandLine`). Every argument that is
text is itself JSON there: `"Path": "\\"C:\\\\\\\\w\\\\\\\\a.py\\""` (all 116 paths of files it changed on one machine, 2026-12-23);
`_records` takes that off, and leaves a call written without it as it is.

What it can tell: a turn whose last step is the model's words with no tool call is finished, unless something it had
started runs on (`_runs_on`); any other turn that did work has no finish mark, so the notice is the read-only "may
still be running, ask first" one, never "stopped" (no stop record has been seen). Not told apart yet: a turn waiting on the person's approval, and one the person cancelled; both
read as unfinished. Not known: the variables Antigravity sets for a command it runs (no `parent_env`), and the words
of a usage-limit stop (an error reading like one is said). Checked read-only on that machine's 51 logs (2026-12-22,
counts only): 42 were judged finished (33) or without work (9), so nothing is said; the 9 judged unfinished were all
ccx's own runs, which `find` leaves out."""
from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from .. import takeover as tk
from . import now_sessions as ns

MAX_ROWS = 20                       # conversations of this folder looked at, newest first; as many opened further up
WORK = {"edit_file", "write_file", "run_command", "invoke_subagent", "run_workflow", "swarm"}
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


def _records(lines) -> Iterator[dict]:
    for e in map(tk.parse_line, lines):
        if not isinstance(e, dict):
            continue
        calls = e.get("tool_calls")
        if isinstance(calls, list):
            e["tool_calls"] = [{**c, "args": _bare(c["args"])} if isinstance(c, dict) and isinstance(c.get("args"), dict)
                               else c for c in calls]
        yield e


def _bare(args: dict) -> dict:
    """The arguments without the JSON around each text. None for one that begins so but has no end (cut off): what it
    names is not known. A call with a text that is neither was written without it: nothing is changed."""
    out = {}
    for k, v in args.items():
        out[k] = v
        if not isinstance(v, str):
            continue
        try:
            x = json.loads(v, strict=False)
        except (ValueError, RecursionError):
            if not v.startswith('"'):
                return args
            x = None
        if x is None or isinstance(x, str):
            out[k] = x
    return out


def _started_by_ccx(f: Path, deadline: float = float("inf")) -> bool:
    """Its first request begins with ccx's own mark: a conversation ccx started, not the person's."""
    try:
        with open(f, "rb") as fh:
            for e in _records(tk.whole_lines(fh, deadline=deadline)):
                if e.get("type") == "USER_INPUT":
                    return tk.started_by_ccx(request(e.get("content")))
    except OSError:
        return True
    return False


def find(folders: list[Path], deadline: float, skip=frozenset(), above=(), every=False, since=None):
    since, rows, seen = time.time() - tk.MAX_AGE_S if since is None else since, [], set()
    for group in (folders, above):                      # apart: a busy folder further up does not crowd this one out
        new = [x for x in conversations(group, since) if x[3] not in seen] if group else []
        seen.update(x[3] for x in new)                  # opened in both: this workspace's own
        rows += new[:None if every or since is not None else MAX_ROWS]
    for mtime, size, f, cid, opened in sorted(rows, key=lambda x: x[0], reverse=True):
        tk.check(deadline)
        if cid not in skip and not _started_by_ccx(f, deadline):
            yield f, cid, mtime, size, opened


# What runs on by itself, and the end of it. Seen with the real CLI 1.6.3 and a made-up model (2026-12-23), and in shape in
# 101 real logs: a command not over after `WaitMsBeforeAsync`, a sub-agent or a timer leaves a result that says so; when
# it ends a SYSTEM_MESSAGE comes, and the model goes on with nobody asking. The result's own line never changes. A
# sub-agent's own message is no end (it may go on), "has gone idle" is, and waits for the commands it left running; its
# own log is asked as well (`_settle`). A workflow (`run_workflow`) reads like a command. A worker of a `swarm`, which
# only the person calls for, rests and is woken by any post: only "killed" is an end.
# A `schedule` whose result is not RUNNING set no timer ("Wait cancelled (agent already has undelivered messages)." is
# DONE). Not seen: that a timer with a `TimerCondition` ended early is what its description says, no record does.
_HEAD = r"\A(?:(?:Created|Completed) At: .*\n)*"
_RUNS_ON = re.compile(_HEAD + r"Tool is running as a background task with task id: (\S+)")
_SUBAGENT = re.compile(_HEAD + r"Created the following subagents?:")
_CHILD = re.compile(r'"conversationId"\s*:\s*"([\w-]+)"')
_TOLD = re.compile(_HEAD + r'Message sent to "([\w-]{36})"')          # a sub-agent told something is at work again
_CANCELLED = re.compile(_HEAD + r'Task "(\S+)" cancell?ed')
_KILLED = re.compile(_HEAD + r"Successfully killed \d+ subagent")
_MESSAGE = re.compile(r"\[Message\] timestamp=\S+ sender=(\S+) priority=(\S+) content=([\s\S]*)")
_ENDED = re.compile(r'Task id "(\S+)" (?:finished|was cancell?ed)')
_IDLE = re.compile(r"Subagent (\S+) has gone idle")
_WORKER = re.compile(_HEAD + r'\{"status":"(added|killed)"')
_NAME = re.compile(r'"name"\s*:\s*"([^"]+)"')
_LAST_TIME = re.compile(r"Cron schedule completed ")
_ALL_STOPPED = re.compile(r"\[Notice\] All your subagents and background tasks have been stopped")
WAITS = (b"running as a background task", b"Created the following subagent", b"Message sent to", b'"schedule"', b'"swarm"')


def _runs_on(st: dict, e: dict) -> None:
    said, kind = e.get("content") if isinstance(e.get("content"), str) else "", e.get("type")
    if kind == "PLANNER_RESPONSE":
        st["asked"] = [c for c in e.get("tool_calls") or [] if isinstance(c, dict)]
    elif kind == "GENERIC":                             # the results come in the order of the calls
        call = st["asked"].pop(0) if st.get("asked") else {}
        args, own = call.get("args") if isinstance(call.get("args"), dict) else {}, f"task-{e.get('step_index')}"
        runs = _RUNS_ON.match(said)
        if call.get("name") == "schedule" and e.get("status") == "RUNNING":
            tk.started(st, runs[1].rpartition("/")[2] if runs else own, "timer",
                       again=bool(args.get("CronExpression")), until=str(args.get("TimerCondition") or "").rpartition("/")[2])
        elif runs:
            tk.started(st, runs[1].rpartition("/")[2], "command")
        elif _SUBAGENT.match(said):
            for child in _CHILD.findall(said) or [own]:
                tk.started(st, child, "agent")
        elif m := _TOLD.match(said):
            tk.started(st, m[1], "agent")
        elif m := _CANCELLED.match(said):
            tk.over(st, m[1].rpartition("/")[2])
        elif _KILLED.match(said) and call.get("name") == "manage_subagents":
            which = _told(args.get("ConversationIds")) or []
            for key in [k for k, x in st["going"].items() if x["kind"] == "agent" and not k.startswith("swarm ") and (args.get("Action") == "kill_all" or k in which)]:
                tk.over(st, key)
        elif call.get("name") == "swarm" and (m := _WORKER.match(said)):
            for worker in _NAME.findall(said):
                tk.started(st, f"swarm {worker}", "agent") if m[1] == "added" else tk.over(st, f"swarm {worker}")
    elif kind == "SYSTEM_MESSAGE" and (m := _MESSAGE.search(said)):
        by, words, wakes = m[1].rpartition("/")[2], m[3], m[2].endswith("HIGH")
        if wakes:                                       # LOW (cancelled, stopped at a restart) wakes nobody
            tk.woken(st)
        for key in [k for k, x in st["going"].items() if wakes and x.get("again") is False and x["until"] in ("any", by) and k != by]:
            tk.over(st, key)                            # a timer set to end early when this comes: nothing says it did
        it, end = st["going"].get(by, {}), _ENDED.match(words)
        if by == "system" and _ALL_STOPPED.match(words):
            st["going"].clear()
        elif by == "system" and (idle := _IDLE.match(words)):
            tk.over(st, idle[1])
        elif end and by in (end[1].rpartition("/")[2], "system"):
            tk.over(st, end[1].rpartition("/")[2])
        elif it.get("again") is False or it.get("again") and _LAST_TIME.match(words):
            tk.over(st, by)                             # a timer that went off, once or for the last time
        elif it.get("kind") == "agent":
            it["said"] = True


def _calls(e: dict) -> list[str]:
    return [str(c.get("name") or "") for c in e.get("tool_calls") or [] if isinstance(c, dict)]


def state(lines: Iterable[str], st: dict | None = None) -> dict:
    st = st or tk.blank()
    for e in _records(lines):
        kind, at = e.get("type"), e.get("created_at")
        if isinstance(at, str) and at:
            st["at"] = at
        _runs_on(st, e)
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


def _told(x) -> list[str] | None:
    """Every text in what a sub-agent was given, whatever its shape (lists and objects are JSON too); None when a part
    of it is cut off."""
    if isinstance(x, str) and x.lstrip()[:1] in ("[", "{"):
        try:
            x = json.loads(x, strict=False)
        except (ValueError, RecursionError):
            return None
    if isinstance(x, (dict, list)):
        parts = [_told(v) for v in (x.values() if isinstance(x, dict) else x)]
        return None if None in parts else [t for part in parts for t in part]
    return None if x is None else [str(x)]


def _where(st: dict, e: dict) -> None:
    """The files a step changed and the folder its command ran in (`Cwd`, when the log gives one)."""
    for c in e.get("tool_calls") or []:
        args = c.get("args") if isinstance(c, dict) else None
        shell = isinstance(c, dict) and c.get("name") == "run_command"
        named = isinstance(args, dict) and (args.get("Path") if c.get("name") in FILES else
                                            args.get("CommandLine") and args.get("Cwd", "") is not None if shell else
                                            _told(args) is not None)
        if isinstance(c, dict) and c.get("name") in WORK and not named:
            tk.did(st, "", None)
        if not isinstance(args, dict):
            continue
        if c.get("name") in FILES:
            tk.changed(st, (args.get("Path"),))
        elif isinstance(args.get("Path"), str) and args["Path"]:        # it read there
            tk.ran_in(st, os.path.dirname(args["Path"]))
        else:                                           # a command; a sub-agent or a search is where this one is
            to = args["Cwd"] if isinstance(args.get("Cwd"), str) else ""
            tk.ran_in(st, to, str(args.get("CommandLine") or ""))
            if c.get("name") in WORK:
                tk.did(st, to, str(args.get("CommandLine") or "") if shell else "\n".join(_told(args) or []), shell)
            st["cwd"] = to or st["cwd"]


def _prompt(line: bytes) -> bool:
    e = tk.parse_line(line.decode("utf-8", "replace"))
    return isinstance(e, dict) and e.get("type") == "USER_INPUT" and bool(request(e.get("content")))


def _work_line(line: bytes) -> bool:
    e = tk.parse_line(line.decode("utf-8", "replace"))
    return isinstance(e, dict) and e.get("type") == "PLANNER_RESPONSE" and any(c in WORK for c in _calls(e))


def _parent(f: Path) -> str:
    """The conversation that this one is a sub-agent of, "" for none or when the index does not tell."""
    try:
        con = ns._agy_open(f.parents[4] / "conversation_summaries.db")
        try:
            row = con.execute("SELECT parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?", (f.parents[2].name,)).fetchone()
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - no index, or one that cannot be read
        return ""
    return str(row[0] or "") if row else ""


def _settle(f: Path, st: dict, deadline: float) -> None:
    """What it wrote to its own parent is its answer, and starts nothing. A sub-agent that has answered is over when its own log says so: it finished, and nothing it started runs on. For
    the desktop app, which on one machine writes the answer (22 of 22) and at most twice "has gone idle"."""
    own = f.parents[2]
    if any(x["kind"] == "agent" for x in st["going"].values()):
        st["going"].pop(_parent(f), None)
    for child in [k for k, x in st["going"].items() if x.get("said") and re.fullmatch(r"[\w-]+", k)]:
        try:
            log = own.parent / child / f.relative_to(own)
            if log.stat().st_size > tk.SCAN:
                continue
            with open(log, "rb") as fh:
                its = state(x.decode("utf-8", "replace") for x in fh if tk.check(deadline) is None)
        except OSError:
            continue
        its["going"].pop(own.name, None)                # it wrote to this one: that is its answer
        if its["turn"] == "done" and not its["going"]:
            tk.over(st, child)


def read(f: Path, size: int, deadline: float) -> dict:
    with open(f, "rb") as fh:
        return tk.last_turn(fh, size, deadline, state, lambda end: _read(fh, end, deadline), WAITS,
                            lambda st: st["turn"] in ("done", "stopped") and _settle(f, st, deadline))


def _read(fh, size: int, deadline: float) -> tuple[dict, int | None]:
    """(where the last turn stands of a log `size` bytes long, where the earliest request it read begins), from the
    last TAIL bytes; with no request in them and the turn not settled, the last request further back (at most SCAN)
    for the quote and the turn's key, and whether work was done in between."""
    start, lines = tk.tail(fh, size)
    st = state(lines)
    if st["begun"]:
        return st, tk.find_on(fh, start, size, (b'"USER_INPUT"',), _prompt) if tk.looks_back(st) else None
    if not start or st["turn"] == "done" and not tk.wakes(st):
        return st, None
    at = tk.rfind_back(fh, start, deadline, (b'"USER_INPUT"',), _prompt)
    if at is None:
        return {**st, "gap": True}, None
    st = state(tk.whole_lines(fh, at, start, deadline))
    gap = fh.tell() < start
    st = {**state(lines, st), "gap": gap or st["gap"]}
    if not st["work"]:
        st["work"] = tk.rfind_back(fh, start, deadline, (b'"PLANNER_RESPONSE"',), _work_line, floor=at) is not None
    return st, at


READER = tk.Reader(find=find, read=read, state=state, settle=_settle)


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
    from ..transcript import redact_words
    d = {"agent": "antigravity", "users": [], "final": "", "plan": [], "files": [], "failed": [], "texts": [],
         "session": path.parent.parent.parent.name, "preference_users": []}
    last = ""                                           # the command of the latest tool call, if it ran one
    for e in _records(tk.split_lines(path.read_text(encoding="utf-8", errors="replace"))):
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
                d["failed"].append({"cmd": last, "exit": "error", "out": redact_words(str(e.get("error") or ""))[-300:]})
            last = ""
    d["files"] = list(dict.fromkeys(d["files"]))
    return d


class _Handoff:
    find = staticmethod(find_session)
    read = staticmethod(read_handoff)


HANDOFF = _Handoff()
