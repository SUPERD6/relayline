"""`ccx ui`: a live view on this machine (proposal G1) and the manager's board (K6). Reading data never calls a
model. The run observer appends deduplicated lifecycle board notices while the UI is open (P2-12). Confirmed
same-origin commands can start work; ordinary data GETs stay read-only. Existing controls include suggested notes
(H5, POST /api/suggestion), and a button that runs one of a fixed set of ccx commands (stop, verify, resume, undo,
q done / budget / accept / resume, run --mode write for a needs_write run; RUNS). Such a button is two requests: /api/act/prepare
names the button (never a command), the server answers the exact command and a one-time nonce, the page shows it
and asks again, and /api/act/run with the nonce runs it once (execute: argv, no shell, no window).
In desktop agent mode, actions requiring a person check are copy-only while verification is unavailable.
Stop and handoff keep both clicks, and queue budget buttons can only set or lower a limit.

Across projects: the runs of every project (as before), plus the queue of every project in the `ccx projects`
catalog, its approval lines, and the catalog's other projects as one quiet list. This month: what sub-agents spent
first, then report.summarize's saving below it (measured, or a model estimate labelled as one, measured totals so
far about even), read in the background every 5 minutes.

What it shows, all read from files ccx and the two tools already write — no model is ever called and the quota
probe is never started (an open page must not cost anything):
  run records      <hub>/ccx/runs/<id>/run.json (+ prompt.md for the task text); live ones are 'running'
  verdicts         <hub>/ccx/ledger.jsonl rows with type=verify (read incrementally)
  work queues      <project>/.ccx/queue/queue.jsonl of every project a recent run worked in (and --project)
  live tokens      the sub-agent's own session file while it runs (Codex rollout-*.jsonl, Claude <session>.jsonl);
                   its last write time is the heartbeat
  quota            quota.pace() over the readings already kept (Codex session logs, <hub>/ccx/quota.jsonl)
  suggested notes  <hub>/ccx/mem-suggestions.json, the pending ones (H5), each with a yes and a no button
  leads            main Claude / Codex conversations written to in the last 15 minutes: model, own sub-agents

Tests and evaluations are marked `test` and the page hides them unless asked ('show evaluations and tests'): runs
`ledger.is_eval` leaves out (eval-*, --no-ab, ccx's probes, dismissed), runs in the system's temporary folder or in
a project's .ccx folder (unless the hub itself is in one: then it is all scratch), and projects, leads and
discussions there.

The home page (P2-10, project_map, /api/data `maps`): one project on one map — the agents and what went between them
(runs sent, board messages, discussions), shared memory linked to the runs whose brief carried a note (read from the
run's prompt.md, never guessed) and how they ended, one receipt per run (tier, rung, cost, the check's cover and
whether the run edited its own tests, review, verdict), this week's spend summed from the records by rung (other ways
only from the published table, never estimated). The overview that was the home page is at #/all.

Grouping: a project = the folder a run worked in (worktrees, ccx's own and `git worktree add` ones, show under their
repository; queues, boards and commands stay in their own folder). A task = one project's work
queue (pieces = its items, split items drill down a level, at most 3), or the runs one lead conversation sent out
(pieces = runs; a fix round or a follow-up stays on its piece). Strings shown to people are keys into
ui_static/strings.json; data (titles, summaries) is sent as plain text and the page escapes it.

Server: standard-library HTTP on 127.0.0.1, a random port. The token rides after '#' in the URL (never sent to the
server, never in a request line) and comes back in an X-CCX-Token header on every data request; Host must be
127.0.0.1 or localhost with this port (DNS rebinding), there are no CORS headers, and the page loads only its own
files (CSP). The page polls every 3 s and says 'still open' every 10 s (and when it is shown again or focused); 60 s
without that and the server exits, 5 minutes when the page's last word was that its tab is hidden.

The decision card (U1) asks /api/judge/<run> for the change from ccx's own snapshots (undo.json -> end.json or
undo.json's `after`), never from the live folder; read-only `git diff` of two object ids, capped in size.

The agents' conversation (U2, docs/board.md): each project's board (<project>/.ccx/board.jsonl, what `ccx say` /
`ccx reply` write) is read incrementally, read only; /api/data carries what waits for the person (a thread stopped
by the machine-message cap, a message that asks the person), /api/conv/<project> the threads, newest first, capped
in size. Board text is written by agents: the page escapes it. The one write (I1): the person's reply, through the
same two steps as a button (/api/say/prepare answers what will be written and a one-time nonce, /api/say/run
writes it once), at most SAY_MAX characters (longer is refused, never cut), written by board.post as the person
(from user, via ui) like `ccx reply`, never run: no command, no shell.

Measured & where tokens go (B1, ccx/tokenflow.py): /api/tokens (period, project, tests) answers the published
numbers, the person's own, and one ledger across Claude and Codex grouped by task with each run's own child sessions;
/api/leadcost (agent, session) parses one lead conversation the ledger names, only when asked, with the functions
behind `ccx lead --breakdown` / `--cache`. Both read only, capped in size.

P2-12 / P2-11: /runs and /runs/<id> serve the same authenticated app; /api/runs and /api/runs/<id> expose complete
records and incremental activity. The home/board composer has its own /api/chat/prepare and /api/chat/run nonce
namespace (60 seconds). A command/option allowlist produces argv, never shell text. UI audit ledger events are
separate from spending rows; the demo confirms spending actions without executing them.
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import importlib
import json
import os
import posixpath
import re
import secrets
import sys
import threading
import time
import traceback
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, urlsplit

from . import agents, board, console, grants, leadview, ledger, personcheck, printed, sessions, ui_grants
from . import queue as wq
from .config import Paths, claude_home, codex_home, current_snapshot, display_snapshot, load_config
from .ledger import is_eval
from .usage import _ts
from .workspace import UndoRecordError, _names_of, canonical, worktree_repo
from .runners import exe_path, real_objects
from .runroot import project_root  # noqa: F401  (moved out so non-UI callers skip this module; ui.project_root stays, #1527)
from .stopreasons import NOT_WRONG  # stop reasons that say nothing about the work; ui.NOT_WRONG stays (#1527)

STATIC = Path(__file__).resolve().parent / "ui_static"
INTERNAL = ("review:", "quota-probe", "selftest", "handoff-from-transcript")
STALE_MIN = 10                # a running run with no write for this long may be stuck
LEAD_MIN = 15                 # a lead conversation counts as current when written to this recently
POLL_S, BEAT_S, IDLE_S, FIRST_BEAT_S = 3, 10, 60, 120
HIDDEN_IDLE_S = 300           # a page that said it is hidden (browsers beat ~1/min there): idle this long, then exit
QUOTA_EVERY_S, LEADS_EVERY_S, MONTH_EVERY_S = 60, 15, 300
ACT_TTL_S = 120               # a prepared action must be confirmed within this long, once
TITLE_MAX = 90
VERDICTS_TO_KNOW = 30         # verdicts before "how much was saved" is worth a number


# ------------------------------------------------------------------ reading files (cached by mtime)
class Reader:
    """Keeps what it read between polls: a file is parsed again only when its mtime or size changed, and the
    ledger and live session files are read from where the last read stopped."""

    def __init__(self, p: Paths, *, keep_last: bool = True, wait: float = 0):
        self.p = p
        self.config = console.DisplayConfig()
        self.codex_source = {}
        self.keep_last = keep_last                  # False: a half-written file reads as None, not the last copy
        self.patience = round(wait / 0.05)          # how often `records` may ask again for files that are held, in all
        self._json: dict[Path, tuple] = {}
        self._locked: dict[Path, tuple] = {}        # run.json -> its stamp when it stayed locked: waited for once
        self._tail: dict[tuple, dict] = {}
        self.skipped: dict[Path, int] = {}          # journal -> its lines `records` could not read
        self.shut: set[Path] = set()                # journals `records` could not open the last time
        self._busy: set[str] = set()
        self._found: dict[str, Path | None] = {}
        self._timed: dict[str, tuple[float, object]] = {}
        self._notes: dict[Path, tuple] = {}         # prompt.md -> the shared notes its brief carried (P2-10)
        self._run_rows: dict[Path, tuple] = {}      # list rows: unchanged records/briefs are not re-read
        self._briefs: dict[Path, tuple] = {}        # the sidebar/overview shares the five-second refresh
        self._line_generation = 0
        self._waiting = None
        self._draft_key = secrets.token_bytes(32)

    def draft_version(self, entry: dict) -> str:
        """Compare draft targets without sending a hidden message body or file IDs to the page."""
        data = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode("ascii")
        return hmac.digest(self._draft_key, data, "sha256").hex()

    def json_file(self, f: Path, *, stat=None):
        try:
            st = stat if stat is not None else f.stat()
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        hit = self._json.get(f)
        if hit and hit[0] == key:
            return hit[1]
        last = hit[1] if hit and self.keep_last else None      # half-written: the last good copy, if kept
        if f.name == "run.json":                               # #1566: the one reader of run records
            wait = 0 if last is not None or self._locked.get(f) == key else ledger.SHOW_WAIT
            val, why = ledger.look_record(f, wait)
            if why == ledger.REFUSED:
                self._locked[f] = key
            if why:
                return last
        else:
            try:
                val = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return last
        self._json[f] = (key, val)
        return val

    def lines(self, f: Path, fold, start, *, strict=False):
        """Fold each new complete line into a running state (fold(state, line) -> state); returns the state."""
        try:
            st = f.stat()
            size = st.st_size
        except OSError:
            if strict:
                raise
            return start
        key = (f, fold.__name__)                     # one file can be read for different things
        t = self._tail.get(key)
        stamp = (st.st_dev, st.st_ino, size, st.st_mtime_ns, st.st_ctime_ns)
        if t is not None and t["stamp"] == stamp:
            return t["state"]
        # A growing file is an append only if the bytes at both ends of the previous read still match.
        # Same-length writes, replacement files and changed prefixes start a new cursor generation.
        reset = t is None or size <= t["pos"] or stamp[:2] != t["stamp"][:2]
        try:
            with open(f, "rb") as fh:
                if not reset:
                    head = fh.read(min(t["pos"], 4096))
                    fh.seek(max(0, t["pos"] - 4096))
                    tail = fh.read(min(t["pos"], 4096))
                    reset = (hashlib.sha256(head).digest(), hashlib.sha256(tail).digest()) != t["edges"]
                if reset:
                    self._line_generation += 1
                    identity = json.dumps([str(f), stamp, self._line_generation]).encode()
                    t = self._tail[key] = {"pos": 0, "state": start, "rest": b"",
                                           "source": hashlib.sha256(identity).hexdigest()[:20]}
                fh.seek(t["pos"])
                chunk = fh.read(size - t["pos"])
                fh.seek(0)
                head = fh.read(min(size, 4096))
                fh.seek(max(0, size - 4096))
                tail = fh.read(min(size, 4096))
                t["edges"] = (hashlib.sha256(head).digest(), hashlib.sha256(tail).digest())
                t["stamp"] = stamp
        except OSError:
            if strict:
                self._tail.pop(key, None)
                raise
            return t["state"] if t else start
        if chunk:
            t["pos"] = size
            data = t["rest"] + chunk
            *full, t["rest"] = data.split(b"\n")
            for raw in full:
                line = raw.decode("utf-8", errors="surrogateescape" if strict else "replace").strip()
                if line:
                    t["state"] = fold(t["state"], line)
        return t["state"]

    def records(self, f: Path, read_line) -> list[dict]:
        """Every record of a ledger, board or queue file, reading only what was added since the last call. The file's
        owner says what a line is: `read_line(line)` -> a record, or None when it cannot be read. Those lines are
        counted in `skipped`, and so is a file that cannot be opened (named in `shut`; meanwhile it gives what was read
        before). A last line without its newline is a record once it is whole, as in the owner's own
        reading; half of one is still being written: no record, not counted."""
        key = (f, _fold_record.__name__)                # one state per file: it has one owner
        last = self._tail.get(key)
        self.shut.discard(f)
        while True:
            try:
                self.lines(f, _fold_record, {"read": read_line, "rows": [], "bad": 0}, strict=True)
                break
            except (FileNotFoundError, NotADirectoryError):
                self.skipped[f] = 0
                return []
            except OSError as exc:
                if last:
                    self._tail[key] = last              # `lines` dropped it: the next failed read needs it too
                if isinstance(exc, PermissionError) and self.patience > 0:
                    self.patience -= 1
                    time.sleep(0.05)
                    continue
                self.shut.add(f)
                if not last:
                    self.skipped[f] = 1
                    return []
                break
        t = self._tail[key]
        self.skipped[f] = t["state"]["bad"] + (f in self.shut)
        rest = t["rest"].decode("utf-8", errors="surrogateescape")
        if rest.strip() and (row := read_line(rest)) is not None:
            return [*t["state"]["rows"], row]
        return t["state"]["rows"]

    def cfg(self) -> dict:
        snapshot = current_snapshot(self.p)
        return snapshot if snapshot is not None else self.every("cfg", 30, lambda: load_config(self.p))

    def every(self, key: str, seconds: float, make):
        hit = self._timed.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
        val = make()
        self._timed[key] = (time.time(), val)
        return val

    def find(self, key: str, search):
        if key not in self._found or self._found[key] is None:
            self._found[key] = search()
        return self._found[key]


def _fold_record(state: dict, line: str) -> dict:
    row = state["read"](line)
    if row is None:
        state["bad"] += 1
    else:
        state["rows"].append(row)
    return state


def _log_failure(path: str) -> None:
    """The failing request and its traceback, in the server's own output (#1177): the page never gets them."""
    try:
        print(f"ccx ui: {path[:200]!r} failed", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
    except (AttributeError, OSError, ValueError):      # no stderr, or it is closed: still answer the page
        pass


def shown_project(home: Path) -> Path:
    """The project a folder of records (`project_root`) is shown and counted under: a `git worktree add` folder counts
    as its repository, by the workbench's rule (#1174). For showing only: queues, boards and commands stay in the
    folder itself."""
    from .workbench import _group
    return _group(home)


def shown_root(cwd: str | None) -> Path | None:
    home = project_root(cwd)
    return home and shown_project(home)


def _has_linked_worktrees(root: Path) -> bool:
    """A main checkout with `git worktree add` folders that still exist (ccx's own write worktrees do not count).
    Reads git's list under .git/worktrees; no git process."""
    from .workspace import worktree_repo
    try:
        for entry in (root / ".git" / "worktrees").iterdir():
            try:
                marker = entry / (entry / "gitdir").read_text(encoding="utf-8").strip()   # that folder's .git file
                if marker.is_file() and worktree_repo(marker.parent) is None:
                    return True
            except (OSError, ValueError):
                continue
    except OSError:                                    # no worktrees, or `root` is itself a linked one
        pass
    return False


def scratch_roots(p: Paths) -> list[Path]:
    """Where tests and evaluations work: the system's temporary folder. None when the hub itself is in it (a
    throwaway hub, e.g. an A/B round's: there everything is scratch, so nothing is set apart)."""
    import tempfile
    try:
        tmp = Path(tempfile.gettempdir()).resolve()
        hub = p.hub.resolve()
    except OSError:
        return []
    return [] if hub == tmp or tmp in hub.parents else [tmp]


def is_scratch(path: str | Path | None, roots: list[Path]) -> bool:
    """A folder in the temporary folder, or inside a project's .ccx folder (ccx's own trials): not real work. A ccx
    worktree is judged by its repository instead, so the .ccx/worktrees layout alone does not make it one."""
    if not path:
        return False
    c = _work_folder(str(path))
    return ".ccx" in c.parts or any(c == _resolved(str(r)) or _resolved(str(r)) in c.parents for r in roots)


@functools.lru_cache(maxsize=4096)
def _resolved(path: str) -> Path:                   # the page asks every 3 s about the same few hundred folders
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)


@functools.lru_cache(maxsize=4096)
def _work_folder(path: str) -> Path:
    """`path` resolved; a ccx worktree counts as its repository: with worktree.location = inside it is under
    <repo>/.ccx too (#1198)."""
    c = _resolved(path)
    if ".ccx" in c.parts:                           # only then: this runs for every record at session start
        from .workspace import worktree_repo
        c = worktree_repo(c) or c
    return c


def is_test(rec: dict, roots: list[Path]) -> bool:
    """A run that was a test, an evaluation, a probe or a dismissed leftover: nobody waits on it."""
    return bool(is_eval({**rec, "no_ab": (rec.get("route") or {}).get("no_ab")}) or is_scratch(rec.get("cwd"), roots))


def _pid(root: Path) -> str:
    return "p" + hashlib.sha1(str(_resolved(str(root))).lower().encode("utf-8")).hexdigest()[:10]


def _sid(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", text)[:64]


def _brief_of(run_dir: Path, rd: Reader | None = None) -> str:
    f = run_dir / "prompt.md"
    try:
        st = f.stat()
        key = st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
        hit = rd._briefs.get(f) if rd else None
        if hit and hit[0] == key:
            return hit[1]
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r"## Task\n(.*?)(?:\n## Finish|\Z)", text, re.S)
    brief = m.group(1).strip() if m else "\n".join(text.splitlines()[1:]).strip()
    if rd:
        rd._briefs[f] = key, brief
    return brief


def _short(text: str) -> str:
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "")
    return line if len(line) <= TITLE_MAX else line[:TITLE_MAX - 1] + "…"


# ------------------------------------------------------------------ live usage from the sub-agent's session file
def _fold_codex(state: dict, line: str) -> dict:
    if '"token_count"' in line:
        try:
            info = ((json.loads(line).get("payload") or {}).get("info") or {})
        except ValueError:
            return state
        tot = info.get("total_token_usage")
        if tot:
            state = {**state, "tokens": int(tot.get("input_tokens", 0) or 0) + int(tot.get("output_tokens", 0) or 0)}
    return state


def _fold_claude(state: dict, line: str) -> dict:
    if '"assistant"' in line and '"usage"' in line:
        try:
            e = json.loads(line)
        except ValueError:
            return state
        m = e.get("message") or {}
        u = m.get("usage") or {}
        if e.get("type") == "assistant" and u and m.get("id") not in state["ids"]:
            state["ids"].add(m.get("id"))
            state["tokens"] += sum(int(u.get(k, 0) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                                    "cache_read_input_tokens", "output_tokens"))
            state["model"] = m.get("model") or state.get("model")
    return state


def _session_file(rd: Reader, agent: str, sid: str) -> Path | None:
    """The session file of `sid` under the agent's own folder (its adapter's home), found by the reader its adapter
    names (`live_file`, else `session_file`); None for a tool whose reader does not find a file by its id (#1199)."""
    def search():
        s = sessions.of(agent)
        home = agents.get(agent).home() if agent in agents.NAMES and agents.get(agent).home else None
        find = s and (s.live_file or s.session_file)
        return find(sid, home) if find and home is not None else None
    return rd.find(f"{agent}:{sid}", search)


def cli_of(name: str | None, cfg: dict) -> str | None:
    """The CLI an agent name runs on: itself, or for a provider (e.g. deepseek) the CLI it is configured on."""
    pv = (cfg.get("providers") or {}).get(name or "")
    return str(pv.get("agent", "claude")) if pv is not None else name


def live(rd: Reader, rec: dict) -> dict:
    """Tokens so far and the last sign of life of a running run."""
    beat = 0.0
    run_dir = rd.p.runs / rec["run_id"]
    for f in (run_dir, run_dir / "run.json"):
        try:
            beat = max(beat, f.stat().st_mtime)
        except OSError:
            pass
    out = {"beat": beat, "tokens": None}
    sid = rec.get("session_id")
    cli = cli_of(rec.get("to"), rd.cfg())
    if sid and cli in ("codex", "claude"):
        f = _session_file(rd, cli, sid)
        if f:
            try:
                out["beat"] = max(beat, f.stat().st_mtime)
            except OSError:
                pass
            st = rd.lines(f, _fold_codex, {"tokens": 0}) if cli == "codex" else \
                rd.lines(f, _fold_claude, {"tokens": 0, "ids": set(), "model": None})
            out["tokens"] = st["tokens"]
    return out


# ------------------------------------------------------------------ one run -> one piece on the chart
def _usd(rec: dict) -> float:
    return round(sum(a.get("ae_usd") or 0 for a in rec.get("attempts") or [])
                 + float((rec.get("review") or {}).get("usd") or 0), 6)


def _tokens(rec: dict) -> int:
    return sum(int(v or 0) for a in rec.get("attempts") or [] for v in (a.get("usage") or {}).values())


def _quota_units(rec: dict, cfg: dict) -> float:
    from .ledger import record_quota
    if rec.get("quota_units") is not None:
        return rec["quota_units"]
    return round(sum(record_quota(rec, cfg).values()), 6)


def _chat_folder(root: Path) -> tuple[int, int] | None:
    """A preview names a resolved directory. Refuse a redirected or replaced folder on reuse."""
    try:
        if root.is_absolute() and root.is_dir() and root.resolve(strict=True) == root:
            info = root.stat()
            return info.st_dev, info.st_ino
    except (OSError, ValueError, RuntimeError):
        pass
    return None


class _Held:
    """Keeps folders open as long as this object lives, so that a deleted one's number is not given to a new folder at
    the same path (ext4 and tmpfs reuse it at once). Windows and macOS do not reuse the numbers. Best effort."""

    def __init__(self, *paths):
        self.fds = []
        for path in paths if os.name == "posix" else ():
            try:
                self.fds.append(os.open(path, os.O_RDONLY | os.O_DIRECTORY))
            except (OSError, ValueError):
                pass                                  # gone or not readable: its state still has to match

    def __del__(self):
        while self.fds:
            os.close(self.fds.pop())


def _folder_state(path) -> tuple[str, tuple[int, int] | None]:
    """Where a path leads now and which directory is there, None when there is none."""
    folder = canonical(path)
    return str(folder), _chat_folder(folder)


def _preview_argument(value: str) -> str:
    """Quote an argument for display and keep literal escapes distinct from invisible characters."""
    quoted = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in quoted)


def _q(s: str) -> str:
    """One argument of the copied command line, for bash, PowerShell and cmd: in double quotes when a shell would not
    keep it whole, with look-alikes for what is not kept between quotes (printed.inside_quotes). Only the copied text:
    a button runs its argv."""
    s = printed.inside_quotes(str(s))
    if s and not re.search(r"\s|[&|<>^;'(){},*?\[\]\\" + printed.SINGLE_MARKS + r"]|^[#~@=]|^-.*\.", s):
        return s
    tail = len(s) - len(s.rstrip("\\"))             # a \ just before the closing quote would take it along
    return '"' + s + "\\" * tail + '"'


def _action_preview(argv: list[str]) -> str:
    """Keep familiar commands when safe, otherwise show the exact arguments as data."""
    return _manual_command(argv) or "[" + ", ".join(_preview_argument(v) for v in argv) + "]"


def _manual_command(argv: list[str]) -> str | None:
    # Never silently change the project, destination or task to make it printable.
    if any(printed.inside_quotes(x) != x or "\\\\" in x for x in argv) or "".join(argv).count("%") >= 2:
        return None
    return " ".join(_q(x) for x in argv)


# K6: the ccx commands a button may run from the page (`run: true`); anything else is shown to copy. Each spends
# (starts a sub-agent: runs in the background) or only records something (runs at once, waits for its answer).
# `undo` puts back the files of one write run (from ccx's own snapshot; new files are moved aside, never deleted)
# and starts nothing; `q accept` merges finished worktree pieces and runs their checks, so it runs in the
# background like a spending one, but it starts no agent (a demo hub may run it: it only touches demo data).
RUNS = {("verify",): "record", ("stop",): "record", ("q", "done"): "record", ("q", "budget"): "record",
        ("handoff",): "record",       # U7: the switch-lead panel; writes a note in the project, starts nothing
        ("undo",): "record", ("q", "accept"): "long",
        ("resume",): "spend", ("run",): "spend", ("q", "resume"): "spend"}
PERSON_KINDS: dict[tuple, str | None] = {
    ("verify",): "verify", ("q", "done"): "accept", ("q", "accept"): "merge", ("undo",): "undo",
    ("resume",): "spend", ("run",): "spend", ("q", "resume"): "spend",
    ("stop",): None, ("handoff",): None, ("q", "budget"): None,
}
FILLS = ("{reason}", "{note}", "{usd}")          # filled in by the page's form, checked by the server (fill())
REASONS = ("unfinished", "wrong", "overreach", "other")


def _button_key(argv: list[str]) -> tuple[str, ...]:
    """The command words used for both the button allowlist and person checks."""
    if not argv or argv[0] != "ccx":
        return ()
    words = [x for x in argv[1:] if not x.startswith("-")]
    # Only a person at the CLI may lift a pause. argparse accepts abbreviated long options too.
    if words[:1] == ["stop"] and any(arg in ("--l", "--li", "--lif", "--lift") for arg in argv):
        return ()
    if argv[1:3] == ["q", "--cwd"]:                  # ccx q --cwd ROOT resume
        words = ["q", *argv[4:5]]
    return tuple(words[:2] if words[:1] == ["q"] else words[:1])


def _work_folders(p, argv: list[str]) -> list[str]:
    """The folders a button's agent would work in, the project's or the run's own first: a resume continues where its
    run was, and `q resume` where the pieces it goes on with were. A ccx worktree comes with its repository. Empty for
    a button that starts no agent."""
    if _op(argv) != "spend":
        return []
    if argv[1] == "resume":
        found = [ledger.load_run(p, argv[2]).get("cwd") or "."]
    else:
        found = [argv[argv.index("--cwd") + 1] if "--cwd" in argv else "."]
    if argv[1] == "q":
        from .commands.workqueue import item_runs
        root = Path(found[0])
        for it in wq.load(root)["items"].values():
            doing = it["status"] == "doing"
            if doing or it.get("resume"):
                runs = item_runs(p, root, it) if doing else []
                if it.get("run"):
                    with suppress(OSError, ValueError):     # that piece cannot go on, the others can
                        runs.append(ledger.load_run(p, it["run"]))
                found += [r["cwd"] for r in runs if r.get("cwd")]
    return list(dict.fromkeys(str(x) for cwd in found for x in (cwd, worktree_repo(cwd)) if x))


def _op(argv: list[str]) -> str | None:
    """'record' | 'long' | 'spend' for a ccx command a button may run, else None (shown to copy only)."""
    return RUNS.get(_button_key(argv))


def _person_status() -> dict:
    """A failed provider probe is not consent. Both the page and the effect points use this result."""
    try:
        status = personcheck.status()
    except Exception:  # Do not expose provider diagnostics in the response.
        return {"available": False, "why": "unavailable"}
    if not isinstance(status, dict) or not isinstance(status.get("available"), bool):
        return {"available": False, "why": "unavailable"}
    return status


def person_kind(argv: list[str]) -> str | None:
    """The verified grant kind for a button, independent of the current dashboard mode."""
    key = _button_key(argv)
    if key == ("run",):
        for i, arg in enumerate(argv):
            if arg == "--":
                break
            if arg == "--mode=write" or (arg == "--mode" and argv[i + 1:i + 2] == ["write"]):
                return "write_mode"
    # New runnable commands require verification until explicitly classified.
    return PERSON_KINDS.get(key, "spend") if key in RUNS else None


def _btn(label: str, cmd, style: str = "", prose: bool = False) -> dict:
    """A button. cmd is an argv list (a ccx command: maybe runnable from the page) or a string (copy only). prose:
    the string is a message for the person to give the lead, not a command (the page labels it so)."""
    if isinstance(cmd, str):
        out = {"label": label, "cmd": cmd, "style": style, "run": False}
        if prose:
            out["prose"] = True
        return out
    op = _op(cmd)
    out = {"label": label, "cmd": " ".join(x if x in FILLS else _q(x) for x in cmd), "argv": cmd, "style": style,
           "run": op is not None, "spends": op == "spend", "person": person_kind(cmd)}
    if op == "long":
        out["bg"] = True                             # runs in the background, spends nothing (q accept)
    return out


LEAD_FIXES = ("Run {rid} still fails its independent review after one fix round: check each [must] item in "
              "`ccx show {rid}` (review.issues) against the diff, fix the real ones yourself and drop the wrong ones, "
              "then `ccx verify {rid} --ok 1|0`.")


_START: dict | None = None


def start_hint() -> dict:
    """The empty overview's two lines: the same first delegation README and `ccx setup` suggest, and `ccx demo`
    (only once that command exists in this ccx)."""
    global _START
    if _START is None:
        from .setup import first_command
        try:
            from .cli import build_parser
            import argparse
            sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
            demo = "ccx demo" if "demo" in sub.choices else None
        except Exception:  # noqa: BLE001 — the hint is a nicety
            demo = None
        _START = {"first": first_command("codex"), "demo": demo}
    return _START


def _act(rec: dict, verdict: dict | None, now: float, beat: float | None) -> dict | None:
    """What the person is asked to do about this run, or None. kind: decide (red) | review (amber)."""
    rid = rec["run_id"]
    res = rec.get("result") or {}
    kind = rec.get("kind")
    show = _btn("b_see", f"ccx show {rid} --full")
    if rec.get("state") == "running":
        if beat and now - beat > STALE_MIN * 60:
            return {"kind": "decide", "what": "a_stale", "why": ["w_stale", {"m": int((now - beat) // 60)}],
                    "buttons": [show, _btn("b_stop", ["ccx", "stop", rid], "bad")]}
        return None
    if verdict is not None or (rec.get("verdict") or {}).get("ok") is not None or rec.get("dismissed"):
        return None                                  # judged (by the person, the lead or ccx's soft verdict), dismissed
    if kind == "needs_write":
        return {"kind": "decide", "what": "a_needs_write", "why": ["w_needs_write", {}],
                "buttons": [show, _btn("b_allow_write",
                                       ["ccx", "run", "--mode", "write", "--cwd", rec.get("cwd") or ".",
                                        f"Make the changes run {rid} listed as needed (see ccx show {rid} --full)"],
                                       "primary"),
                            _btn("b_not_needed", ["ccx", "verify", rid, "--ok", "0", "--reason", "other", "--note",
                                                  "not needed"])]}
    if kind == "review_failed":
        issues = "; ".join((rec.get("review") or {}).get("issues") or [])[:300]
        return {"kind": "decide", "what": "a_review_failed", "why": ["w_review_failed", {"by": _who_rung(
            (rec.get("review") or {}).get("by"))}],
                "issues": (rec.get("review") or {}).get("issues") or [],
                # the same rule as the run's hint and the agent-delegate skill: the lead checks each [must] against
                # the diff and fixes the real ones itself (a message to paste to the lead, copy only); another round
                # is the secondary choice, as it costs a run. The person may also overrule the review: an ok verdict
                # with a note saying so (ccx verify), which starts nothing
                "buttons": [show, _btn("b_lead_fixes", LEAD_FIXES.format(rid=rid), "primary", prose=True),
                            _btn("b_one_more", ["ccx", "resume", rid, "The review still finds: " + issues]),
                            _btn("b_accept_anyway", ["ccx", "verify", rid, "--ok", "1", "--note",
                                                     "review overruled: the person accepted it"], "good"),
                            _btn("b_myself", ["ccx", "verify", rid, "--ok", "0", "--reason", "wrong", "--note",
                                              "handled by hand"])]}
    if kind == "check_broken":                       # the command tested nothing: fix the check, not the code
        c = rec.get("check") or {}
        return {"kind": "decide", "what": "a_check_broken", "why": ["w_check_broken", {"cmd": c.get("cmd") or "",
                                                                                         "why": c.get("broken") or ""}],
                "buttons": [show, _btn("b_new_check", f'ccx resume {rid} "what to test" --check "..."', "primary")]}
    if kind == "no_changes":                         # said done/partial, changed nothing: met already, or not done
        return {"kind": "decide", "what": "a_no_changes", "why": ["w_no_changes", {}],
                "buttons": [show, _btn("b_make_change", ["ccx", "resume", rid, "nothing was changed: make the change"],
                                       "primary"),
                            _btn("b_already_met", ["ccx", "verify", rid, "--ok", "1", "--note",
                                                   "the task was already met"])]}
    if kind == "check_failed":
        c = rec.get("check") or {}
        return {"kind": "decide", "what": "a_check_failed", "why": ["w_check_failed", {"cmd": c.get("cmd") or "",
                                                                                         "exit": c.get("exit")}],
                "buttons": [show, _btn("b_fix_check", ["ccx", "resume", rid, "the check fails: fix it"], "primary")]}
    if kind in ("quota", "capacity", "timeout"):
        ra = ((rec.get("attempts") or [{}])[-1]).get("retry_after")
        # a stalled run (run.stall_minutes, #339) is kept as kind "timeout": named as what stopped it (#343)
        name = "stalled" if kind == "timeout" and rec.get("stalled") else kind
        return {"kind": "decide", "what": "a_" + name,
                "why": ["w_" + name, {"at": ra}],
                "buttons": [_btn("b_resume", ["ccx", "resume", rid], "primary"), show]}
    if kind in ("over_budget", "max_usd"):
        cap = rec.get("max_usd") if isinstance(rec.get("max_usd"), dict) else {}
        if cap.get("unit") == "tokens" and isinstance(cap.get("cap"), int):        # as many again; no form for a number
            return {"kind": "decide", "what": "a_over_budget", "why": ["w_max_usd", {}], "buttons": [show, _btn(
                "b_resume", ["ccx", "resume", rid, "--max-tokens", str(cap["cap"])], "primary")]}
        return {"kind": "decide", "what": "a_over_budget", "why": ["w_" + kind, {}], "buttons": [show, _btn(
            "b_more_budget", ["ccx", "resume", rid, "--budget" if kind == "over_budget" else "--max-usd", "{usd}"], "primary")]}
    if rec.get("auth_problem"):
        return {"kind": "decide", "what": "a_auth", "why": ["w_auth", {"agent": rec.get("to")}],
                "buttons": [_btn("b_login", f"{rec.get('to')} login", "primary")]}
    if kind == "env":
        # the machine, not the task (delegate.env_failure): trying again meets the same wall, so no "Try again";
        # the fix (delegate.env_hint's, in the page's language) says what to do, doctor checks the setup (copy only,
        # not run from the page), and ccx resume continues once it is fixed
        agent = rec.get("to") or ""
        err = rec.get("env_error") or ""
        if not err:                                  # no reason kept: the exit code, else no empty brackets
            ex = ((rec.get("attempts") or [{}])[-1]).get("exit")
            err = f"exit {ex}" if ex not in (None, "") else ""
        why = (("w_env_codex" if agent == "codex" else "w_env") if err else
               ("w_env_codex_noerr" if agent == "codex" else "w_env_noerr"))
        from .delegate import disk_full, env_cause
        if disk_full(err):
            why = "w_env_disk"
        elif env_cause(err, agent):                   # Codex's sandbox UAC prompt cancelled: named as the hint names it
            why = "w_env_codex_uac"
        return {"kind": "decide", "what": "a_env",
                "why": [why, {"agent": agent, "err": err, "rid": rid}],
                "buttons": [show, _btn("b_doctor", "ccx doctor", "primary")]}
    if words := leadview.waits_for_the_person(rec):
        return {"kind": "decide", "what": "a_look", "why": ["w_look", {"s": words}], "buttons": [show]}
    if not rec.get("ok") or res.get("status") in ("failed", "blocked"):
        return {"kind": "decide", "what": "a_failed", "why": ["w_failed", {}],
                "buttons": [show, _btn("b_retry", ["ccx", "resume", rid, "Try again: " + (
                    res.get("summary") or rec.get("error") or "")[:200]], "primary")]}
    if res.get("status") in ("done", "partial"):
        # P0-8: its check passed only on tests the sub-agent wrote or changed: say so where the person decides
        return {"kind": "review", "what": "a_review", "why": ["w_self_checked", {}] if kind == "ok_self_checked" else None,
                "reasons": True,
                "buttons": [_btn("b_ok", ["ccx", "verify", rid, "--ok", "1"], "good"),
                            _btn("b_bad", ["ccx", "verify", rid, "--ok", "0", "--reason", "{reason}", "--note",
                                           "{note}"], "bad"),
                            _btn("b_see_change", _diff_cmd(rec))]}
    return None


def fill(argv: list[str], given: dict | None) -> list[str]:
    """The button's argv with the page's form values put in, each checked: a reason from REASONS, a note of at most
    200 printable characters, an amount 0 < USD <= 10000. Every value is one argument (no shell ever sees it)."""
    given = given or {}
    reason = given.get("reason") if given.get("reason") in REASONS else "other"
    note = re.sub(r"[\x00-\x1f\x7f]", " ", str(given.get("note") or "")).strip()[:200] or reason
    if "{reason}" not in argv:
        note = f"{reason}: {note}" if note != reason else reason
    out = []
    for x in argv:
        if x == "{reason}":
            x = reason
        elif x == "{note}":
            x = note
        elif x == "{usd}":
            try:
                usd = float(given.get("usd"))
            except (TypeError, ValueError):
                raise ValueError("an amount in USD") from None
            if not 0 < usd <= 10000:
                raise ValueError("an amount between 0 and 10000 USD")
            x = f"{usd:.2f}"
        out.append(x)
    return out


def _diff_cmd(rec: dict) -> str:
    files = (rec.get("result") or {}).get("files_changed") or []
    cwd = rec.get("cwd") or "."
    words = [str(x) for x in (cwd, *files[:8])]                        # names must stay exact, or none is written
    exact = all(printed.inside_quotes(x) == x and "\\\\" not in x for x in words) and "".join(words).count("%") < 2
    return f"git -C {_q(cwd)} diff -- " + " ".join(_q(f) for f in files[:8]) if files and exact else \
        f"ccx show {rec['run_id']} --full"


def _who_rung(rung: str | None) -> str:
    if not rung:
        return ""
    bits = str(rung).split(":")
    return " · ".join(b for b in bits[:2] if b)


STEP = {"sent": 0, "working": 1, "self": 2, "check": 3, "review": 4, "verdict": 5, "done": 6}


def _undo_state(rd: Reader, rec: dict) -> tuple[bool, dict]:
    """(can be undone, what the card says about an undo): a finished write run with ccx's undo snapshot (undo.json)
    can be put back from the page (`ccx undo <id> --apply`) until there is an undone.json. `undone`: when;
    `undo_left` (#892, #969): what that record says is still there, so the page does not call it undone as a whole;
    `undo_unreadable`: there is a record but it cannot be read, so neither can be said. File reads only, no git."""
    if rec.get("state") == "running" or rec.get("mode") != "write":
        return False, {}
    run_dir = rd.p.runs / str(rec["run_id"])
    f = run_dir / "undone.json"
    if not f.exists():
        return (run_dir / "undo.json").is_file(), {}
    try:
        done = rd.json_file(f)
    except RecursionError:                          # a damaged record: deeply nested
        done = None
    ts = done.get("ts") if isinstance(done, dict) else None
    lists = {k: done[k] for k in UNDO_LISTS if k in done} if isinstance(done, dict) else {}
    if (type(ts) not in (int, float) or not 0 < ts < 1e12            # NaN and Infinity fail the range too
            or not all(isinstance(v, list) and all(isinstance(n, str) for n in v) for v in lists.values())):
        return False, {"undo_unreadable": True}
    left: dict = {}
    for k, v in lists.items():
        if v:                                       # a hand-made name may hold a lone surrogate: still sendable
            left[k] = [n.encode("utf-8", "replace").decode("utf-8") for n in v[:UNDO_LIST_MAX]]
            left[f"{k}_n"] = len(v)
    if left and done.get("lists_scope") == "group":                 # #890: the lists of all runs undone together
        left["group"] = True
    return False, {"undone": float(ts), **({"undo_left": left} if left else {})}


UNDO_LISTS = ("not_undone", "not_moved", "not_restored", "new_left", "left_untracked", "left_ignored")    # what undone.json says was not taken back
UNDO_LIST_MAX = 30                 # files named in the page's undo confirm box and partial-undo note


def _record_unreadable(run_id: str) -> str:
    # neutral: the card reads a list `ccx undo` may not need, so the terminal either says why or just undoes
    return f'ccx cannot read this run\'s undo record: use "ccx undo {run_id}" in a terminal to check it or undo there'


def undo_preview(p: Paths, run_id: str, *, full=False) -> dict:
    """What the page's "Undo this run" would do now, from `ccx undo <id>`'s own dry run, for the confirm box.
    LookupError (said on the page) when the page must not offer it: the run or a link going on from it is running,
    it was undone already, git cannot list the files, or the undo would also put back files this run did not leave
    changed (a later commit, the person's own edits elsewhere, other runs' work: `ccx undo` restores everything
    that differs from the run's base). Those go to the terminal, where the dry run lists them first. Checked when
    the button is prepared and again just before it runs."""
    from .workspace import chain_running, undo
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise LookupError("bad run id")
    run_dir = p.runs / run_id
    patience = ledger.Patience()
    rec, why = ledger.look_record(run_dir / "run.json", patience=patience)
    if rec is None:
        raise LookupError(f"no ccx run {run_id}" if why == ledger.MISSING else
                          f"{ledger.cannot_read(run_id)}: reload in a moment, or `ccx undo {run_id}` in a terminal")
    if rec.get("state") == "running":
        raise LookupError("this run is running again: undo it after it has finished")
    if (run_dir / "undone.json").exists():
        raise LookupError("this run was undone already: reload")
    busy, unread = chain_running(p, run_id, patience) or (None, None)
    if unread:
        raise LookupError(f"{ledger.cannot_read(unread)}, so nobody can tell whether a run works on these files now: "
                          f"try again in a moment, or `ccx undo {run_id}` in a terminal says more")
    if busy:
        raise LookupError(f"run {busy} goes on from this one and is running: undo after it has finished")
    try:
        dry = undo(p, run_id, apply=False)
    except UndoRecordError as e:                # the reason and the ways out are long: the terminal shows them
        raise LookupError(_record_unreadable(run_id)) from e
    except (OSError, ValueError, KeyError) as e:
        raise LookupError(f"ccx undo could not read this run's snapshot: {e}") from e
    if dry.get("git_error"):
        raise LookupError(dry["git_error"])
    if dry.get("nothing_to_undo"):
        raise LookupError(dry["nothing_to_undo"])
    if dry.get("also_undone"):                # #890: the page would undo more than the run it shows
        raise LookupError(f"undo would also undo run(s) {', '.join(dry['also_undone'])}, which went on from this one. "
                          f"`ccx undo {run_id}` in a terminal lists everything first")
    left = dry.get("left_alone") or []
    if left:                                  # #833: the confirm box has no place to say what stays: terminal
        more = f" and {len(left) - 5} more" if len(left) > 5 else ""
        raise LookupError(f"undo would leave files that appeared or changed after the run as they are "
                          f"({', '.join(left[:5])}{more}). `ccx undo {run_id}` in a terminal lists everything first")
    ignored = dry.get("left_ignored") or []
    if ignored:                               # #1222: the confirm box has no place to say what stays: terminal
        more = f" and {len(ignored) - 5} more" if len(ignored) > 5 else ""
        raise LookupError("undo would leave files as they are that git ignored when the run started (or that cannot "
                          f"be told), because the run changed a .gitignore ({', '.join(ignored[:5])}{more}). "
                          f"`ccx undo {run_id}` in a terminal lists everything first")
    only_index = [x for x in dry.get("unstage") or [] if x not in dry["move_aside"] and x not in (dry.get("aliases") or {})]
    if only_index:                            # #896: index-only changes still require a terminal
        raise LookupError(f"undo would also take files out of the git index that it neither puts back nor moves "
                          f"({', '.join(only_index[:5])}). `ccx undo {run_id}` in a terminal lists everything first")
    card = judge(p, run_id)
    if card.get("note") == "j_bad_record":
        raise LookupError(_record_unreadable(run_id))
    own = card.get("changed")
    if own is None:
        raise LookupError(f"ccx has no record of the tree this run left, so the page cannot check what undo would "
                          f"touch: `ccx undo {run_id}` in a terminal lists it first")
    fold = (lambda s: s.casefold()) if os.name == "nt" else (lambda s: s)
    mine = {fold(c["path"]) for c in own}
    touched = [*dry["restore"], *dry["move_aside"]]      # real names already (git -z), not C-quoted (#1034)
    extra = [x for x in touched if fold(x) not in mine]
    if extra:
        more = f" and {len(extra) - 5} more" if len(extra) > 5 else ""
        raise LookupError(f"undo would also put back files this run did not leave changed ({', '.join(extra[:5])}"
                          f"{more}): a later commit, your own edits or another run's work. `ccx undo {run_id}` in a "
                          "terminal lists everything first; undo there if that is what you want")
    if full:  # A protected preview must show and bind every path, including those after the classic page's limit.
        if dry.get("apply_blocked"):
            raise LookupError(dry["apply_blocked"])
        return dry
    return {"restore": list(dry["restore"])[:UNDO_LIST_MAX],
            "move_aside": list(dry["move_aside"])[:UNDO_LIST_MAX],
            "chain_from": dry.get("chain_from")}


def merge_preview(p: Paths, argv: list[str]) -> None:
    """The page's Merge button (`ccx q accept <id> --cwd <root>`, run in the background): `q accept --dry-run`
    first, so a refusal (a protected branch checked out, uncommitted changes, another writer, ...) comes back to
    the page at once instead of only into the background job's log. LookupError with its reasons."""
    from .accept import accept
    try:
        root = Path(argv[argv.index("--cwd") + 1])
    except (ValueError, IndexError):
        raise LookupError("the Merge button names no project folder: reload") from None
    out, _ = accept(p, load_config(p), root, [argv[3]], dry_run=True)
    if out.get("refused"):
        left = out.get("unfinished")            # #1229: a cut-off accept's merge: both ways on and where its record is
        raise LookupError("ccx q accept would refuse: " + "; ".join(f"{r.get('id')}: {r.get('why')}"
                                                                   for r in out["refused"])
                          + (f". What to do: {left['next']}" if left else ""))
    if not out.get("plan"):
        raise LookupError("there is nothing to merge for this piece: reload")


def piece_of_run(rd: Reader, rec: dict, verdict: dict | None, now: float, title: str) -> dict:
    atts = rec.get("attempts") or []
    last = atts[-1] if atts else {}
    first = rec.get("first_rung") or ""
    model = last.get("model") or (first.split(":")[1] if first.count(":") >= 1 else "")
    res = rec.get("result") or {}
    running = rec.get("state") == "running"
    lv = live(rd, rec) if running else {"beat": None, "tokens": None}
    act = _act(rec, verdict, now, lv["beat"])
    v = verdict if verdict is not None else rec.get("verdict")
    skip = []
    if not rec.get("check"):
        skip.append(STEP["check"])
    if not rec.get("review") or (rec.get("review") or {}).get("verdict") in ("not-run", "skipped"):
        skip.append(STEP["review"])
    if running:
        status, step = "run", STEP["working"]
    elif act and act["kind"] == "decide":
        status = "decide"
        step = {"check_failed": STEP["check"], "check_broken": STEP["check"], "review_failed": STEP["review"]}.get(rec.get("kind"), STEP["working"])
    elif act and act["kind"] == "review":
        status, step = "review", STEP["verdict"]
    elif v is not None and v.get("ok") is False:
        status, step = "fail", STEP["verdict"]
    else:
        status, step = "done", STEP["done"]
    secs = round(sum(a.get("seconds") or 0 for a in atts), 1)
    if running:
        secs = round(now - float(rec.get("ts") or now), 1)
    rv = rec.get("review") or {}
    piece = {
        "id": _sid(rec["run_id"]), "run_id": rec["run_id"], "title": title, "worker": rec.get("to"),
        "headline": leadview.record_headline(rec),
        "model": model, "effort": last.get("effort"), "mode": rec.get("mode"), "status": status, "step": step,
        "skip": skip, "secs": secs, "usd": _usd(rec), "quota_units": _quota_units(rec, rd.cfg()),
        "tokens": lv["tokens"] if running and lv["tokens"] else _tokens(rec),
        "live": running, "beat": lv["beat"], "ts": rec.get("ts"),
        "reviewer": _who_rung(rv.get("by")) if rv.get("verdict") not in (None, "not-run", "skipped") else None,
        "summary": res.get("summary") or rec.get("error") or "", "files": res.get("files_changed") or [],
        "verification": _clip(res.get("verification"), JUDGE_TEXT_MAX),     # U1: what the agent says it checked
        "check": check_view(rec.get("check")),                              # ... and what ccx ran (cmd, exit, tail)
        "review": ({"verdict": rv.get("verdict"), "issues": rv.get("issues") or [],
                    **({"skipped": rv["skipped"]} if rv.get("skipped") else {})} if rv else None),
        "verdict": ({"ok": v.get("ok"), "soft": bool(v.get("soft")), "reason": v.get("reason")} if v else None),
        "attempts": len(atts), "rungs": [a.get("rung") for a in atts],
        "native": [{"id": k[-8:], "tokens": int(sum(x.values())) if isinstance(x, dict) else 0}
                   for k, x in (rec.get("codex_children") or {}).items()],
        "act": act,
        "ctl": [_btn("b_stop", ["ccx", "stop", rec["run_id"]], "bad")] if running and not act else [],
    }
    can_undo, undo_note = _undo_state(rd, rec)
    if can_undo:                                     # shown beside the change on the card (U1), two steps as always
        piece["ctl"].append({**_btn("b_undo", ["ccx", "undo", rec["run_id"], "--apply"], "bad"),
                             "note": "act_undo_note"})
    piece.update(undo_note)
    return piece


def hist_of_run(rec: dict, title: str) -> list[dict]:
    """The 'history' timeline of one run: sent, escalations, review, outcome, verdict."""
    out = [{"ts": rec.get("ts"), "k": "h_sent", "p": {"t": title, "w": rec.get("to") or "",
                                                       "m": ((rec.get("attempts") or [{}])[0]).get("model") or ""}}]
    t = float(rec.get("ts") or 0)
    prev = None
    for a in rec.get("attempts") or []:
        t += float(a.get("seconds") or 0)
        if prev and a.get("rung") != prev.get("rung"):
            out.append({"ts": t, "k": "h_moved", "p": {"from": prev.get("rung") or "", "to": a.get("rung") or ""}})
        prev = a
    rv = rec.get("review") or {}
    if rv.get("verdict") in ("pass", "issues", "unclear"):
        out.append({"ts": t, "k": "h_review_" + rv["verdict"], "p": {"by": _who_rung(rv.get("by")), "t": title},
                    "tone": "bad" if rv["verdict"] == "issues" else "ok" if rv["verdict"] == "pass" else ""})
    if rec.get("state") == "finished":
        k = "over_budget" if rec.get("kind") == "max_usd" else rec.get("kind")
        st = (rec.get("result") or {}).get("status")
        key = ("h_" + k) if k in ("needs_write", "check_failed", "check_broken", "review_failed", "quota", "capacity", "timeout",
                                  "over_budget", "no_changes", "env", "ok_self_checked") \
            else "h_done" if rec.get("ok") and st in ("done", "partial") else "h_failed"
        if key == "h_timeout" and rec.get("stalled"):
            key = "h_stalled"
        out.append({"ts": t, "k": key, "p": {"t": title},
                    "tone": "ok" if key == "h_done" else "" if key == "h_ok_self_checked" else "bad"})
    v = rec.get("verdict") or {}
    if v.get("ok") is not None:
        out.append({"ts": v.get("ts") or t, "k": "h_verdict_ok" if v["ok"] else "h_verdict_bad",
                    "p": {"t": title, "soft": bool(v.get("soft"))}, "tone": "ok" if v["ok"] else "bad"})
    return out


# ------------------------------------------------------------------ lead conversations
def _first_user_text(f: Path, agent: str) -> str:
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for n, line in enumerate(fh):
                if n > 400:
                    break
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                text = ""
                if agent == "claude" and e.get("type") == "user" and not e.get("isSidechain"):
                    c = (e.get("message") or {}).get("content")
                    if isinstance(c, list):
                        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                    text = c if isinstance(c, str) else ""
                elif agent == "codex" and (e.get("payload") or {}).get("type") == "user_message":
                    text = (e.get("payload") or {}).get("message") or ""
                lines = [x for x in text.splitlines() if x.strip() and not x.lstrip().startswith("<")]
                if lines:                                # "1" or "ok" names nothing: the run's own title is better
                    return _short("\n".join(lines)) if len(lines[0].strip()) >= 6 else ""
    except OSError:
        pass
    return ""


def _tail_lines(f: Path, nbytes: int = 200_000) -> list[str]:
    try:
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - nbytes))
            return fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _claude_leads(since: float, mine: set[str]) -> list[dict]:
    root = claude_home() / "projects"
    out = []
    for f in (root.glob("*/*.jsonl") if root.exists() else []):
        try:
            mt = f.stat().st_mtime
        except OSError:
            continue
        if mt < since or f.stem in mine:
            continue
        model, cwd = "", ""
        for line in reversed(_tail_lines(f)):
            if '"assistant"' in line and '"model"' in line:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("isSidechain"):
                    continue
                model, cwd = (e.get("message") or {}).get("model") or "", e.get("cwd") or ""
                break
        if not model or model.startswith("<"):
            continue
        helpers = []
        sub = f.parent / f.stem / "subagents"
        for h in (sub.glob("agent-*.jsonl") if sub.is_dir() else []):
            try:
                if h.stat().st_mtime >= since:
                    helpers.append({"id": h.stem[-8:], "model": _last_model(h)})
            except OSError:
                pass
        out.append({"agent": "claude", "model": model, "session": f.stem, "cwd": cwd, "last": mt,
                    "helpers": helpers})
    return out


def _last_model(f: Path) -> str:
    for line in reversed(_tail_lines(f, 60_000)):
        if '"model"' in line:
            try:
                return ((json.loads(line).get("message") or {}).get("model")) or ""
            except ValueError:
                continue
    return ""


def _codex_leads(since: float, mine: set[str]) -> list[dict]:
    root = codex_home() / "sessions"
    days = {time.strftime("%Y/%m/%d", time.localtime(t)) for t in (since, time.time())}
    out = []
    for d in days:
        for f in ((root / d).glob("rollout-*.jsonl") if (root / d).is_dir() else []):
            try:
                mt = f.stat().st_mtime
                with open(f, encoding="utf-8", errors="replace") as fh:
                    meta = (json.loads(fh.readline() or "{}").get("payload") or {})
            except (OSError, ValueError):
                continue
            sid = meta.get("id") or f.stem
            if mt < since or sid in mine or meta.get("originator") == "codex_exec":
                continue
            src = meta.get("source")
            if isinstance(src, dict) and src.get("subagent"):
                continue
            model = ""
            for line in reversed(_tail_lines(f)):
                if '"turn_context"' in line:
                    try:
                        model = ((json.loads(line).get("payload") or {}).get("model")) or ""
                    except ValueError:
                        continue
                    break
            from .usage import codex_children
            kids = codex_children(sid, since)
            out.append({"agent": "codex", "model": model, "session": sid, "cwd": meta.get("cwd") or "",
                        "last": mt, "helpers": [{"id": k[-8:], "model": ""} for k in kids]})
    return out


def leads(rd: Reader, mine: set[str]) -> list[dict]:
    def make():
        since = time.time() - LEAD_MIN * 60
        found = []
        for fn in (_claude_leads, _codex_leads):
            try:
                found += fn(since, mine)
            except Exception:  # noqa: BLE001 — a tool's odd file never breaks the page
                pass
        return sorted(found, key=lambda x: -x["last"])[:6]
    return rd.every("leads", LEADS_EVERY_S, make)


def _lead_of_session(rd: Reader, sid: str, caller: str | None) -> dict:
    """agent/model/title of the conversation that sent runs out (read once per session)."""
    def look():
        readable = sorted(sessions.readable())              # claude, codex: the two whose files the page reads
        for agent in ([caller] if caller in readable else []) + readable:
            f = _session_file(rd, agent, sid)
            if f:
                model = _last_model(f) if agent == "claude" else ""
                if agent == "codex":
                    for line in reversed(_tail_lines(f)):
                        if '"turn_context"' in line:
                            try:
                                model = ((json.loads(line).get("payload") or {}).get("model")) or ""
                            except ValueError:
                                continue
                            break
                return {"agent": agent, "model": model, "title": _first_user_text(f, agent)}
        return {"agent": caller if _can_lead(caller) else None, "model": "", "title": ""}
    return rd.every(f"lead:{sid}", 30, look)


# ------------------------------------------------------------------ quota (readings only, never the probe)
def _fold_rate(state: dict, line: str) -> dict:
    """Codex quota samples, as usage.codex_events reads them (token_count lines carry rate_limits)."""
    if '"rate_limits"' not in line:
        return state
    from .quota import _codex_sample, collect_lines
    state["bad"] += collect_lines([line], lambda e: _codex_sample(e, state["rows"], token_only=True))
    return state


def _codex_rates(rd: Reader, days: float = 8) -> list[dict]:
    """quota.codex_readings(), but only the new part of each session file is read on later calls."""
    from .quota import _Source
    source = _Source()
    root, now = codex_home() / "sessions", time.time()
    since = now - days * 86400
    active = set()
    out = []
    dates = {time.strftime("%Y/%m/%d", time.localtime(now - k * 86400)) for k in range(int(days) + 2)}
    for date in sorted(dates, reverse=True):
        # glob/is_dir can silently swallow a permission error.
        try:
            with os.scandir(root / date) as entries:
                for entry in entries:
                    if not (entry.name.startswith("rollout-") and entry.name.endswith(".jsonl")):
                        continue
                    try:
                        if entry.stat().st_mtime < since:
                            continue
                        path = Path(entry.path)
                        sample = rd.lines(path, _fold_rate, {"rows": [], "bad": 0}, strict=True)
                        active.add(path)
                    except FileNotFoundError:      # archived while we looked
                        continue
                    except OSError:
                        source.unreadable = True
                        continue
                    source.bad_lines += sample["bad"]
                    out.extend(r for r in sample["rows"] if r["ts"] >= since)
        except FileNotFoundError:
            continue
        except OSError:
            source.unreadable = True
    # Quota scans own only these cursors. The same reader may follow live activity in the same files.
    for key in list(rd._tail):
        if key[1] == _fold_rate.__name__ and key[0] not in active:
            rd._tail.pop(key, None)
    rd.codex_source = source.report(out)
    return out


def quota_view(rd: Reader, wait: bool = True, *, sources: dict | None = None) -> list[dict]:
    """Pace of every quota window from the readings already on disk. wait=False (the server): the first read of
    a week of Codex logs takes seconds, so it runs in the background and the page shows quota a moment later."""
    names = agents.quota_readers() if sources is not None else tuple(dict.fromkeys((*agents.NAMES, *_ui_providers(rd))))

    def placeholders(error=None):
        return [{"agent": agent, "window": None, "used": None, "projected": None, "resets_at": None,
                 "read_at": None, "loading": error is None,
                 "read_error": _clip(f"{type(error).__name__}: {error}", 240) if error is not None else None}
                for agent in names]

    def make():
        from . import quota
        out = []
        for agent in names:
            readings, unreadable = [], False
            if agent == "codex":
                readings = _codex_rates(rd)
                report = rd.codex_source or quota._Source().report(readings)
                unreadable = report["state"] == "unreadable"
                if sources is not None:
                    sources[agent] = report
            elif agent == "claude":
                source = quota._Source()
                readings = quota.claude_readings(rd.p, **({} if sources is None else {"_source": source}))
                if sources is not None:
                    sources[agent] = source.report(readings)
            for win, w in quota.windows(readings).items():
                out.append({"agent": agent, "window": quota.window_name(win), **{k: w.get(k) for k in (
                    "used", "projected", "projected_at_reset", "resets_at", "hours_left", "reading_age_min",
                    "freshness", "note")},
                    "read_at": w["at"], "minutes": w["minutes"]})
            if not any(w["agent"] == agent for w in out):
                out.append({"agent": agent, "window": None, "used": None, "projected": None,
                            "resets_at": None, "read_at": None, "freshness": None, "reading_age_min": None})
                if sources is None and unreadable:
                    out[-1]["read_error"] = "unreadable"
        return out

    # Reading errors and freshness change independently of the cached session-file scan. Never probe here.
    if sources is not None:
        # The panel has its own worker and last good snapshot. Recheck even a failed scan on the next poll.
        # No probe metadata, local CLI lookup or display strings are needed.
        return make()
    rows = _later(rd, "quota", QUOTA_EVERY_S, make, wait, placeholders(), placeholders)
    probes = rd.json_file(rd.p.state / "quota-refresh.json") or {}
    try:
        threshold = float((rd.cfg().get("quota") or {}).get("auto_refresh_min", 60) or 60)
    except (TypeError, ValueError):
        threshold = 60
    threshold = threshold if threshold > 0 else 60
    now, out = time.time(), []
    readers = agents.quota_readers()          # the adapters ccx reads quota for (#1199)
    for row in rows:
        row = dict(row)
        if (row["agent"] in readers and row.get("read_at") is None and not row.get("loading") and not row.get("read_error")
                and not (isinstance(probes, dict) and probes.get(row["agent"]))
                and not rd.every(f"{row['agent']}-bin", 60, lambda a=row["agent"]: _lead_ready(a))):
            continue                          # not installed, never read or probed: no row asking to probe it
        stamp = row.get("read_at")
        age = max(0, (now - stamp) / 60) if stamp is not None else None
        probe = probes.get(row["agent"]) if isinstance(probes, dict) else None
        row.update(freshness=round(age, 1) if age is not None else None,
                   reading_age_min=round(age) if age is not None else None,
                   stale=age is not None and age > threshold, auto_refresh_min=threshold,
                   loading=bool(row.get("loading")), read_error=row.get("read_error"),
                   unknown=row.get("used") is None and not row.get("loading") and not row.get("read_error"),
                   error=(_clip(probe.get("error"), 240) or None) if isinstance(probe, dict) else None,
                   probe_at=probe.get("ts") if isinstance(probe, dict) else None)
        row["reader"] = row["agent"] in readers
        row["refresh_command"] = {"claude": "ccx quota --probe", "codex": "ccx quota --refresh"}.get(row["agent"])
        out.append(row)
    return out


def _later(rd: Reader, key: str, seconds: float, make, wait: bool, empty, on_error=None):
    """rd.every(key, seconds, make), except that with wait=False a slow first read runs in the background and the
    page gets `empty` (then the last value) until it is done. A failure gives on_error(error), or `empty`."""
    def safe():
        try:
            return make()
        except Exception as error:  # noqa: BLE001 — odd files never break the page
            return on_error(error) if on_error else empty
    hit = rd._timed.get(key)
    if wait or (hit and time.time() - hit[0] < seconds):
        return rd.every(key, seconds, safe)
    if key not in rd._busy:
        rd._busy.add(key)

        def bg():
            try:
                rd._timed[key] = (time.time(), safe())
            finally:
                rd._busy.discard(key)
        threading.Thread(target=bg, daemon=True).start()
    return hit[1] if hit else empty


# ------------------------------------------------------------------ K6: across projects, this month
def _catalog(rd: Reader) -> dict[Path, dict]:
    """The `ccx projects` catalog by resolved folder (read again only when the file changes)."""
    from . import projects
    cat = rd.json_file(projects.store(rd.p)) or {}
    return {_resolved(str(e["path"])): e for e in cat.get("projects") or [] if isinstance(e, dict) and e.get("path")}


def _rules(rd: Reader, e: dict) -> list[dict]:
    """Lines of the project's rule files that speak of approval or a freeze, quoted (projects.approval_rules)."""
    from . import projects
    return rd.every(f"rules:{e['path']}", MONTH_EVERY_S,
                    lambda: [{"file": Path(r["file"]).name, "line": r["line"], "text": r["text"]}
                             for r in projects.approval_rules(e, 6)])


def _level(rd: Reader, e: dict | None) -> str | None:
    """A catalog project's autonomy level (L0/L1/L2) when ccx has that module (K4: level_for(entry, p=) ->
    {level, ...}); else, or for a folder outside the catalog, nothing is shown."""
    if not e:
        return None

    def look():
        try:
            autonomy = importlib.import_module(__package__ + ".autonomy")     # by sys.modules: tests can hide it
            v = autonomy.level_for(e, p=rd.p)
        except Exception:  # noqa: BLE001 — not there (yet) or odd: no badge
            return None
        v = v.get("level") if isinstance(v, dict) else v
        return str(v) if re.fullmatch(r"L\d", str(v or "")) else None
    return rd.every(f"level:{e['path']}", 30, look)


def _inbox(rd: Reader) -> int | None:
    """How many issues wait to be taken in when ccx has that module (K5); else None and nothing is shown."""
    def look():
        try:
            intake = importlib.import_module(__package__ + ".intake")
            v = intake.pending(rd.p)
        except Exception:  # noqa: BLE001
            return None
        return v if isinstance(v, int) else len(v) if hasattr(v, "__len__") else None
    return rd.every("inbox", 30, look)


def month_start(now: float) -> float:
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def month_view(rd: Reader, wait: bool = True) -> dict | None:
    """This calendar month's sub-agent spend and the saving `ccx report` computes (the same rule: measured by
    `ccx trial` when it has enough tasks, else a model estimate against the lead's own price). Read from the
    ledger in the background every few minutes; None until the first read is done."""
    cfg = load_config(rd.p)
    mode = (cfg.get("billing") or {}).get("mode", "api")
    def make():
        from . import report
        now = time.time()
        start = month_start(now)
        with display_snapshot(rd.p, cfg):  # make can run on a background thread
            s = report.summarize(rd.p, report.collect(rd.p, max(1 / 24, (now - start) / 86400), include_lead=False))
        t = s["totals"]
        return {"since": start, "sub_usd": t["sub_ae"], "runs": t["runs"], "saving": t["saving"],
                "quota_units": t.get("sub_quota_units", 0), "billing": s.get("billing", {"mode": "api"}),
                "kind": t["saving_kind"], "ci95": t["saving_ci95"], "n": t["saving_n"]}
    key = "month" if mode == "api" else f"month:{mode}"
    return _later(rd, key, MONTH_EVERY_S, make, wait, None)


# ------------------------------------------------------------------ U7: who leads a project, and switching
HANDOFFS_MAX = 50


def _can_lead(name) -> bool:
    """A tool whose own sessions ccx reads (the lead's name is shown as it was for Claude Code and Codex)."""
    return name in sessions.readable()


def _lead_names() -> tuple[str, ...]:
    """`ccx handoff --to` choices that can sit in the lead's chair: the adapters that can lead (#1199), by name (the
    page always listed claude, codex, dsh in that order)."""
    return tuple(sorted(agents.leads()))


def handoff_history(rd: Reader, root: Path) -> list[dict]:
    """The project's handoffs between leads, oldest first, from the header ccx writes on each file in
    .ccx/handoffs/ (project.handoff): {ts, from, to, file}. Read only; each file's first line only."""
    from .project import _HEAD, _order

    def look():
        d = root / ".ccx" / "handoffs"
        try:
            files = sorted(d.glob("*.md"), key=_order)[-HANDOFFS_MAX:] if d.is_dir() else []
        except OSError:
            return []
        out = []
        for f in files:
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    m = _HEAD.match(fh.readline())
            except OSError:
                continue
            if not m:
                continue
            try:
                ts = time.mktime(time.strptime(m.group(3)[:19], "%Y-%m-%dT%H:%M:%S"))
            except (ValueError, OverflowError):
                continue
            out.append({"ts": ts, "from": _field(m.group(1)), "to": _field(m.group(2)),
                        "file": f.relative_to(root).as_posix()})
        return sorted(out, key=lambda h: h["ts"])
    d = root / ".ccx" / "handoffs"
    try:                                          # read again only when a handoff was added or removed
        key = ("handoffs", d.stat().st_mtime_ns)
    except OSError:
        return []
    hit = rd._json.get(d)
    if hit and hit[0] == key:
        return hit[1]
    val = look()
    rd._json[d] = (key, val)
    return val


def lead_switch(rd: Reader, root: Path, tasks: list[dict]) -> dict:
    """U7, a project's switch-lead panel: the current lead (the newest of: the last handoff's receiver, the lead of
    the most recent task), when each lead worked (from the handoff records), and one button per other lead that runs
    `ccx handoff --to <it> --by <current> --cwd <project>` through the usual prepare / confirm (the server adds
    --from-transcript when the current lead's session file for this folder exists). No lead known: no buttons."""
    hist = handoff_history(rd, root)
    names = _lead_names()
    cands = [(h["ts"], h["to"]) for h in hist if h["to"] in names]
    cands += [(float(t.get("last") or t.get("asked") or 0), (t.get("lead") or {}).get("agent")) for t in tasks
              if (t.get("lead") or {}).get("agent") in names]
    newest = max(cands, key=lambda c: c[0]) if cands else None
    current = newest[1] if newest else None
    # the periods come from the handoff records; a task led by someone else after the last handoff starts one more
    periods, agent, since = [], (hist[0]["from"] if hist else current), None
    for h in hist:
        periods.append({"agent": agent, "since": since, "until": h["ts"]})
        agent, since = h["to"], h["ts"]
    if hist and current and current != agent and newest[0] > since:
        periods.append({"agent": agent, "since": since, "until": newest[0]})
        agent, since = current, newest[0]
    if agent:
        periods.append({"agent": agent, "since": since, "until": None})
    # one button per other lead that is installed here (#1199: never one for a tool this machine does not have)
    # A `ccx demo` hub keeps its buttons for the usual leads whatever this machine has: its leads are demo data and
    # a handoff there only writes a demo file (as before #1199; dsh still only where installed)
    from .demo import is_demo
    shown = set(agents.auto_routed()) if is_demo(rd.p) else set()
    targets = [a for a in names if a != current
               and (a in shown or rd.every(f"{a}-bin", 60, lambda a=a: _lead_ready(a)))]
    ctl = []
    if current:
        for i, a in enumerate(targets):
            b = _btn(f"b_cont_{a}", ["ccx", "handoff", "--to", a, "--by", current, "--cwd", str(root)],
                     "primary" if i == 0 else "")
            b["handoff"] = {"to": a, "by": current}
            ctl.append(b)
    return {"current": current, "ctl": ctl, "periods": periods[-12:], "switches": hist[-12:]}


def _lead_ready(agent: str) -> bool:
    """A lead is offered on the switch-lead panel only where its CLI is installed (dsh since U7, all of them #1199)."""
    try:
        from .runners import find_bin
        return bool(find_bin(agent))
    except Exception:  # noqa: BLE001
        return False


def lead_hist(sw: dict, task: dict) -> list[dict]:
    """The task timeline's lead lines: who led when it was asked, and every switch since (read only)."""
    asked = float(task.get("asked") or 0)
    out = []
    at = next((p["agent"] for p in sw.get("periods") or []
               if (p["since"] is None or p["since"] <= asked) and (p["until"] is None or asked < p["until"])), None)
    if at:
        out.append({"ts": asked, "k": "h_lead_at", "p": {"w": at}})
    for h in sw.get("switches") or []:
        if h["ts"] >= asked:
            out.append({"ts": h["ts"], "k": "h_lead_switch", "p": {"w": h["from"], "w2": h["to"], "f": h["file"]},
                        "tone": "lead"})
    return out


# ------------------------------------------------------------------ the whole page's data
def _unmerged(it: dict) -> bool:
    """A finished worktree piece whose branch was not merged by `ccx q accept` and whose worktree is still there
    (no git here: a branch merged by hand whose worktree is gone shows no Merge button)."""
    wt = it.get("worktree")
    return bool(wt) and not it.get("merged") and Path(wt).exists()


def _queue_pieces(rd: Reader, root: Path, q: dict, recs: dict, verdicts: dict, now: float) -> list[dict]:
    items = q["items"]

    def one(it: dict) -> dict:
        rec = recs.get(it.get("run")) if it.get("run") else None
        title = it.get("title") or _short(it.get("brief") or "")
        if rec:
            pc = piece_of_run(rd, rec, verdicts.get(rec["run_id"]), now, title)
        else:
            pc = {"id": _sid(it["id"]), "run_id": it.get("run"), "title": title, "worker": it.get("agent") or it.get("to"),
                  "model": "", "status": "queued", "step": STEP["sent"], "skip": [], "secs": 0,
                  "usd": float(it.get("cost_usd") or 0), "tokens": 0, "live": False, "summary": it.get("summary") or "",
                  "files": [], "check": None, "review": None, "verdict": None, "attempts": 0, "rungs": [], "native": [],
                  "act": None, "ctl": [], "ts": it.get("added")}
        pc["id"], pc["qid"] = _sid(it["id"]), it["id"]
        pc["usd"] = round(float(it.get("cost_usd") or pc["usd"] or 0), 6)
        st = it.get("status")
        if pending := wq.open_question(it):
            from . import decisions
            show = _btn("b_tree", ["ccx", "q", "ls", "--long", "--cwd", str(root)])
            pc.update(status="decide", title=decisions.describe(pending),
                      act={"kind": "decide", "what": "conv_asks_badge", "held": pending,
                           "why": ["w_q_blocked", {"s": title}], "buttons": [show]})
        elif st == "todo":
            pc.update(status="queued", act=None)
        elif st == "doing" and pc["status"] not in ("run", "decide"):
            pc["status"] = "run"
        elif wq.awaiting_merge(it) and it.get("verdict") is True:
            pc.update(status="review", step=STEP["verdict"],
                      act={"kind": "review", "what": "a_review", "why": None,
                           "buttons": [_btn("b_q_merge", ["ccx", "q", "accept", it["id"], "--cwd", str(root)], "primary")]})
        elif st == "done" and it.get("verdict") is not None:
            pc.update(status="done" if it["verdict"] else "fail", step=STEP["done"], act=None)
            if it["verdict"] is True and _unmerged(it):
                # one order in the CLI (`ccx q ls`) and here: the verdict first, then the merge (`ccx q accept`)
                pc["ctl"] = [{**_btn("b_q_merge", ["ccx", "q", "accept", it["id"], "--cwd", str(root)], "primary"),
                              "note": "act_merge_note"}, *pc.get("ctl", [])]
        elif st == "unverified" and not rec:
            pc.update(status="review", step=STEP["verdict"],
                      act={"kind": "review", "what": "a_review", "why": None,
                           "buttons": [_btn("b_tree", "ccx q tree")]})
        elif st in ("done", "unverified") and pc.get("act") and pc["act"]["kind"] == "review":
            b = pc["act"]["buttons"]
            land = st == "unverified" and it.get("worktree") and not it.get("merged")
            if land:
                b[0] = _btn("b_q_merge", ["ccx", "q", "accept", it["id"], "--cwd", str(root)], "primary")
            else:
                b[0] = _btn(b[0]["label"], ["ccx", "q", "done", it["id"], "--ok", "1", "--cwd", str(root)], b[0]["style"])
            b[1] = _btn(b[1]["label"], ["ccx", "q", "done", it["id"], "--ok", "0", "--note", "{note}", "--cwd",
                                        str(root)], b[1]["style"])
            if not land and it.get("worktree") and not it.get("merged"):
                pc["act"]["then"] = f"ccx q accept {it['id']}"
        elif st == "dep_blocked":
            # waits on a piece that did not finish: the lead settles that one (`ccx q done <id> --ok 1`)
            pc.update(status="decide", act={"kind": "decide", "what": "a_q_dep_blocked",
                                            "why": ["w_q_dep_blocked", {"s": ", ".join(it.get("blocked_by") or [])}],
                                            "buttons": [_btn("b_tree", "ccx q tree")]})
        elif st in ("needs_write", "blocked", "failed") and not pc.get("act"):
            show = _btn("b_see", f"ccx show {it['run']} --full") if it.get("run") else _btn("b_tree", "ccx q tree")
            pc.update(status="decide", act={"kind": "decide", "what": "a_q_" + st, "why": ["w_q_" + st,
                                                                                             {"s": it.get("summary") or ""}],
                                            "buttons": [show, _btn("b_q_resume", ["ccx", "q", "--cwd", str(root),
                                                                                  "resume"], "primary")]})
        act = pc.get("act")
        if act and act.get("what") == "a_review_failed" and it.get("verdict") is None:
            # overruling the review, or handling it by hand, is a verdict on the queue piece (`ccx q done`, which
            # records the run's verdict too): a run verdict alone leaves the piece failed, unmergeable, still listed
            for i, b in enumerate(act["buttons"]):
                if b["label"] == "b_accept_anyway":
                    act["buttons"][i] = _btn(b["label"], ["ccx", "q", "done", it["id"], "--ok", "1", "--note",
                                                          "review overruled: the person accepted it", "--cwd",
                                                          str(root)], b["style"])
                elif b["label"] == "b_myself":
                    act["buttons"][i] = _btn(b["label"], ["ccx", "q", "done", it["id"], "--ok", "0", "--note",
                                                          "handled by hand", "--cwd", str(root)], b["style"])
            if it.get("worktree") and not it.get("merged"):
                act["then"] = f"ccx q accept {it['id']}"
        kids = wq.children(q, it["id"])
        if kids:
            pc["children"] = [one(k) for k in kids]
            if st == "split":                         # waits on its parts: they carry the status, a level down
                pc.update(status="split", act=None, step=STEP["working"])
        return pc
    return [one(items[i]) for i in q["order"] if not items[i].get("parent")]


# ------------------------------------------------------------------ P2-10: one project, one map (the home page)
MAP_RECEIPTS_MAX = 20         # receipts on the map, newest first (the task pages keep every run)
MAP_THREADS_MAX = 12          # board threads plus discussions in the middle
MAP_NOTES_MAX = 8             # notes the memory column names
NOTES_HEAD = "Shared notes that may bear on this task"      # delegate._brief_notes' first line in prompt.md
_NOTE_LINE = re.compile(r"^- #(\d+) \(")


def brief_notes(rd: Reader, run_dir: Path) -> list[int]:
    """The shared notes a run's brief carried, read from the brief itself (prompt.md: NOTES_HEAD, then one
    '- #N (topic): text' line per note): which run used which note is never guessed from times or names."""
    f = run_dir / "prompt.md"
    try:
        st = f.stat()
    except OSError:
        return []
    key = (st.st_mtime_ns, st.st_size)
    hit = rd._notes.get(f)
    if hit and hit[0] == key:
        return hit[1]
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    seqs: list[int] = []
    j = text.find("\n## Task")                 # the notes sit above the task: a brief quoting the line is no note
    j = j if j >= 0 else len(text)
    i = text.find(NOTES_HEAD, 0, j)
    if i >= 0:
        for line in text[i:j].splitlines()[1:]:
            if not line.strip() or line.startswith("#"):        # the block ends at a blank line or the next heading
                break
            m = _NOTE_LINE.match(line)
            if m:
                seqs.append(int(m.group(1)))
    rd._notes[f] = (key, seqs)
    return seqs


def _hard(rec: dict, verdict: dict | None) -> dict | None:
    """The person's own verdict, or None: an automatic (soft) one is not theirs."""
    v = verdict if verdict is not None else rec.get("verdict")
    return v if v and v.get("ok") is not None and not v.get("soft") else None


def _outcome(rec: dict, verdict: dict | None) -> str:
    """right / wrong / open: the person's verdict first, then a run that ended failed; a done run nobody judged, a
    dismissed one, or one stopped by its machine, quota, budget, policy or the person, is open."""
    v = _hard(rec, verdict)
    if v:
        return "right" if v["ok"] else "wrong"
    if rec.get("dismissed"):
        return "open"
    if rec.get("state") == "finished" and rec.get("ok") is False and rec.get("kind") not in NOT_WRONG:
        return "wrong"
    return "open"


def receipt_row(rd: Reader, p: Paths, rec: dict, verdict: dict | None, piece_run: dict[str, str]) -> dict:
    """One run as the map's receipt line: who sent it to whom, the tier and rung it ran on, its spend, what the check
    covered (P1-10: files, and whether the run edited its own yardstick), the review's answer and the verdict."""
    atts = rec.get("attempts") or []
    c = rec.get("check") or {}
    cov = c.get("covers") or {}
    rv = rec.get("review") or {}
    check = None
    if c:
        check = {"passed": None if c.get("stopped") else bool(c.get("passed")),
                 "cmd": _clip(c.get("cmd"), CONV_FIELD)}
        if c.get("stopped"):
            check["stopped"] = True
        if cov.get("unknown"):
            check["unknown"] = True
        elif cov:
            check.update(files=[_field(x) for x in (cov.get("files") or [])[:3]], n=cov.get("n_files"),
                         partial=bool(cov.get("partial")), filtered=bool(cov.get("filtered")),
                         own_only=bool(cov.get("own_tests_only")))
            if cov.get("basis_changed"):
                check["basis_changed"] = [_field(x) for x in (cov.get("edited") or [])[:3]]
    v = _hard(rec, verdict)
    last = atts[-1] if atts else {}
    return {"run_id": rec["run_id"], "piece": piece_run.get(rec["run_id"], rec["run_id"]), "ts": rec.get("ts"),
            "from": rec.get("caller"), "to": rec.get("to"), "tier": last.get("tier") or rec.get("tier"),
            "rung": last.get("rung") or rec.get("first_rung"), "rounds": len(atts),
            "usd": _usd(rec), "quota_units": _quota_units(rec, rd.cfg()),
            "running": rec.get("state") == "running", "ok": rec.get("ok"), "kind": rec.get("kind"),
            "headline": leadview.record_headline(rec),
            "check": check,
            # "skipped" (#427) is shown as such (map_rv_skipped), like the detail panel; only not-run means none
            "review": rv.get("verdict") if rv.get("verdict") not in (None, "not-run") else None,
            "reviewer": _who_rung(rv.get("by")) if rv.get("verdict") not in (None, "not-run", "skipped") else None,
            "verdict": v.get("ok") if v else None, "outcome": _outcome(rec, verdict),
            "notes": brief_notes(rd, p.runs / rec["run_id"])}


def _map_threads(rd: Reader, root: Path, todos: list[dict], since: float) -> tuple[list[dict], dict]:
    """The board's threads (newest first, from messages since `since`) with who took part and whether one waits for the
    person, and the messages between agents counted per pair (from -> to; to `all` counts once)."""
    es = [e for e in board_entries(rd, root) if (_board_ts(e.get("ts")) or 0) >= since]
    wait = {}
    for x in todos:
        wait.setdefault(x["key"], x["kind"])
    by: dict[str, list[dict]] = {}
    pairs: dict[tuple, int] = {}
    for e in es:
        if not isinstance(e.get("from"), str):
            continue
        by.setdefault(str(e.get("thread") or ""), []).append(e)
        a, b = board.vendor_of(e["from"]), board.vendor_of(str(e.get("to") or "all"))
        pairs[(a, b)] = pairs.get((a, b), 0) + 1
    out = []
    for th, msgs in by.items():
        last = msgs[-1]
        out.append({"key": th, "name": _field(th), "n": len(msgs), "last": _board_ts(last.get("ts")),
                    "who": sorted({board.vendor_of(m["from"]) for m in msgs}),
                    "text": _short(str(last.get("text") or "")), "wait": wait.get(th)})
    out.sort(key=lambda x: -(x["last"] or 0))
    return out, pairs


def project_map(rd: Reader, p: Paths, pr: dict, runs: list[dict], verdicts: dict, piece_run: dict[str, str],
                conv: dict | None, talks: list[dict], week_from: float, since: float = 0,
                linked: list[tuple[Path, dict]] = ()) -> dict:
    """P2-10: one project on one page. Middle: the agents and what they said to each other (board threads, `ccx
    discuss` talks, who sent work to whom); left: shared memory and the runs whose brief carried a note, with how
    they ended; right: the receipts; top: this week's actual spend by the rung it ran on. Read only, never a model."""
    root = Path(pr["path"]).resolve()
    runs = sorted(runs, key=lambda r: -float(r.get("ts") or 0))
    rows = [receipt_row(rd, p, r, verdicts.get(r["run_id"]), piece_run) for r in runs]
    threads, todos, pairs = [], [], {}
    # the repository's board and its linked worktrees': each entry opens the conversation it comes from (#1174)
    for folder, c in [(root, conv or {"id": pr["id"]}), *linked]:
        mine = [{**x, "conv": c["id"]} for x in c.get("todos") or []]
        found, said = _map_threads(rd, folder, mine, since)
        threads += [{**x, "conv": c["id"]} for x in found]
        todos += mine
        for k, n in said.items():
            pairs[k] = pairs.get(k, 0) + n
    threads.sort(key=lambda x: -(x["last"] or 0))
    sent: dict[tuple, int] = {}
    for r in runs:
        if r.get("caller") and r.get("to"):
            k = (board.vendor_of(str(r["caller"])), board.vendor_of(str(r["to"])))   # named as the board does
            sent[k] = sent.get(k, 0) + 1
    names = {a for k in [*sent, *pairs] for a in k if a not in ("all", "user")}
    names |= {t["lead"]["agent"] for t in pr["tasks"] if t["lead"].get("agent")}
    edges = [{"from": a, "to": b, "sent": n, "said": 0} for (a, b), n in sent.items()]
    for (a, b), n in pairs.items():
        hit = next((e for e in edges if e["from"] == a and e["to"] == b), None)
        if hit:
            hit["said"] = n
        else:
            edges.append({"from": a, "to": b, "sent": 0, "said": n})
    edges.sort(key=lambda e: -(e["sent"] + e["said"]))
    # memory: the notes the hub has, those about this project, and each run here whose brief carried notes
    from . import memory
    try:
        live = rd.every("mem-live", 30, lambda: memory.live_entries(p))
    except Exception:  # noqa: BLE001 — an odd journal never breaks the page
        live = []
    by_seq = {e.get("seq"): e for e in live}
    used: dict[int, dict] = {}
    for r, row in zip(runs, rows):
        for s in row["notes"]:
            u = used.setdefault(s, {"seq": s, "runs": 0, "right": 0, "wrong": 0, "open": 0, "last": None,
                                    "last_run": None})
            u["runs"] += 1
            u[row["outcome"]] += 1
            if u["last"] is None:                 # runs are newest first
                u["last"], u["last_run"] = r.get("ts"), row["run_id"]
    notes = []
    for u in sorted(used.values(), key=lambda u: -(u["last"] or 0))[:MAP_NOTES_MAX]:
        e = by_seq.get(u["seq"]) or {}
        notes.append({**u, "text": _short(str(e.get("text") or "")), "by": _field(e.get("by")),
                      "topic": _field(e.get("topic")), "gone": not e})
    week = [r for r in runs if float(r.get("ts") or 0) >= week_from]
    rungs: dict[str, dict] = {}
    for r in week:
        for a in r.get("attempts") or []:
            k = a.get("rung") or "?"
            x = rungs.setdefault(k, {"rung": k, "tier": a.get("tier") or r.get("tier"), "usd": 0.0, "runs": 0})
            x["usd"] = round(x["usd"] + float(a.get("ae_usd") or 0), 6)
        rv = r.get("review") or {}
        if rv.get("usd"):                         # the review's own spend: a chip of its own beside the rung's
            by = rv.get("by") or "?"
            x = rungs.setdefault("review:" + by, {"rung": by, "tier": None, "usd": 0.0, "runs": 0, "review": True})
            x["usd"] = round(x["usd"] + float(rv["usd"]), 6)
        for k in {a.get("rung") or "?" for a in r.get("attempts") or []}:
            rungs[k]["runs"] += 1
    spend = {"usd": round(sum(_usd(r) for r in week), 4), "runs": len(week),
             "rungs": sorted(rungs.values(), key=lambda x: -x["usd"])}
    cfg = load_config(p)
    if (cfg.get("billing") or {}).get("mode", "api") == "subscription":
        spend["quota_units"] = round(sum(_quota_units(r, cfg) for r in week), 6)
    return {
        "id": pr["id"], "name": pr["name"],
        "agents": sorted(names), "edges": edges[:12],
        "threads": threads[:MAP_THREADS_MAX], "threads_total": len(threads),
        "todos": todos,
        "talks": [{k: x.get(k) for k in ("id", "question", "state", "usd", "ts")} | {"turns": len(x.get("turns") or [])}
                  for x in talks if shown_root(x.get("cwd")) == root][:MAP_THREADS_MAX],
        "memory": {"total": len(live), "here": sum(memory.relevant(e, root.name) for e in live),
                   "carried": sum(1 for row in rows if row["notes"]), "notes": notes},
        "receipts": rows[:MAP_RECEIPTS_MAX], "receipts_total": len(rows),
        "spend": spend,
    }


def measured_ref(rd: Reader) -> dict | None:
    """The first published table (docs/measured.md, as shipped in ccx/data/measured.json): the map names the other
    arms' measured cost beside this week's spend, never an estimate. None when the package has no table."""
    from . import tokenflow
    m = rd.every("measured", 300, tokenflow.measured)
    tb = next(iter((m or {}).get("tables") or []), None)
    if not tb or not tb.get("rows"):
        return None
    return {"id": tb.get("id"), "date": tb.get("date"), "title": tb.get("title"),
            "rows": [{k: r.get(k) for k in ("arm", "right", "usd_per_success")} for r in tb["rows"]]}


def collect(p: Paths, project: Path | None = None, days: float = 7, rd: Reader | None = None,
            now: float | None = None, quota_wait: bool = True) -> dict:
    """Reads the configuration strictly: the buttons and the export use this too. Only a GET that draws the page
    wraps it in display_snapshot()."""
    rd = rd or Reader(p)
    now = now or time.time()
    since = now - days * 86400
    cfg = load_config(p)
    from . import ledger
    billing = ledger.billing_config(cfg)
    rd.skipped.clear()                               # counted again below, for the files this page shows
    rows = rd.records(p.ledger, ledger.read_row)
    booked = {r.get("run_id"): r for r in rows if not r.get("type")}
    verdicts = ledger.last_verdicts(rows)
    recs: dict[str, dict] = {}
    if p.runs.exists():
        for d in p.runs.iterdir():
            f = d / "run.json"
            try:
                if f.stat().st_mtime < since:
                    continue
            except OSError:
                continue
            rec = rd.json_file(f)
            if isinstance(rec, dict) and rec.get("run_id"):
                if rec["run_id"] in booked and rec.get("state") != "running":
                    rec = {**rec, "quota_units": ledger.row_quota(booked[rec["run_id"]])}
                recs[rec["run_id"]] = rec
    proj = project.resolve() if project else None
    scratch = scratch_roots(p)
    shown = {rid: r for rid, r in recs.items()
             if not r.get("ephemeral") and not str(r.get("label") or "").startswith(INTERNAL)}
    mine = {s for r in recs.values() for s in [r.get("session_id"), *[a.get("session_id") for a in r.get("attempts") or []]] if s}

    # projects and their queues
    roots: dict[Path, dict] = {}

    def root_of(r: dict) -> Path:
        return project_root(r.get("cwd")) or Path(".")

    for r in shown.values():
        roots.setdefault(root_of(r), {})
    catalog = _catalog(rd)                           # K6: every project `ccx projects` knows, by its folder
    for root in catalog:                             # ... a queue there shows even without a recent run here
        if root not in roots and wq.journal(root).exists():
            roots[root] = {}
    tops: dict[Path, Path] = {}                      # a folder of records -> the project it shows under (#1174)

    def top_of(folder: Path) -> Path:
        if folder not in tops:
            tops[folder] = shown_project(folder)
        return tops[folder]

    if proj:                                         # --project names any folder of the repository
        roots = {k: v for k, v in roots.items() if top_of(k) == top_of(proj)}
        roots.setdefault(proj, {})
    tasks_by_root: dict[Path, list[dict]] = {k: [] for k in roots}
    in_queue: set[str] = set()
    for root in roots:
        q = wq.from_events(root, rd.records(wq.journal(root), wq.read_event))
        if not q["items"]:
            continue
        last = max(float(it.get("updated") or it.get("added") or 0) for it in q["items"].values())
        open_ = any(it["status"] not in ("done", "failed") for it in q["items"].values())  # keep unverified visible
        if not open_ and last < since:
            continue
        in_queue |= {it["run"] for it in q["items"].values() if it.get("run")}
        in_queue |= {rid for rid, r in shown.items() if str(r.get("label") or "").startswith("q:") and root_of(r) == root}
        pieces = _queue_pieces(rd, root, q, recs, verdicts, now)
        q_runs = [recs[it["run"]] for it in q["items"].values() if it.get("run") in recs]
        lead_sid = next((r.get("lead_session") for r in q_runs if r.get("lead_session")), None)
        lead = _lead_of_session(rd, lead_sid, q_runs[0].get("caller")) if lead_sid else \
            {"agent": (q_runs[0].get("caller") if q_runs else None), "model": "", "title": ""}
        roots_items = [q["items"][i] for i in q["order"] if not q["items"][i].get("parent")]
        hist = []
        for r in sorted(q_runs, key=lambda r: r.get("ts") or 0):
            it = next((x for x in q["items"].values() if x.get("run") == r["run_id"]), {})
            hist += hist_of_run(r, it.get("title") or "")
        aside = top_of(root) != root                 # each linked worktree keeps its own queue and buttons
        tasks_by_root[root].append({
            "id": f"queue-{_pid(root)}" if aside else "queue", **({"folder": root.name} if aside else {}),
            "kind": "queue", "title": lead.get("title") or (roots_items[0]["title"] if len(roots_items) == 1 else ""),
            "asked": min(float(it.get("added") or now) for it in q["items"].values()), "last": last,
            "lead": {"agent": lead.get("agent"), "model": lead.get("model")}, "helpers": [],
            "spent": wq.spent(q), "budget": q.get("budget_usd"), "pieces": pieces,
            "ctl": [_btn("b_budget", ["ccx", "q", "budget", "{usd}", "--cwd", str(root)])],
            "hist": sorted(hist, key=lambda h: h.get("ts") or 0)[-40:]})

    # the rest: one task per lead conversation (or per run when no lead is known)
    chains: dict[str, str] = {}
    piece_run: dict[str, str] = {}
    for rid, r in sorted(shown.items(), key=lambda x: x[1].get("ts") or 0):
        if rid in in_queue:
            continue
        base = r.get("review_of") or (r.get("resumed_from") if not r.get("continued") else None)
        chains[rid] = chains.get(base, base) if base and base in shown else rid
    groups: dict[str, list[str]] = {}
    for rid, head in chains.items():
        r = shown[head]
        key = r.get("lead_session") or f"run-{head}"
        if proj and top_of(root_of(r)) != top_of(proj):
            continue
        groups.setdefault(key, [])
        if head not in groups[key]:
            groups[key].append(head)
    for key, heads in groups.items():
        first = shown[heads[0]]
        root = root_of(first)
        lead = _lead_of_session(rd, first["lead_session"], first.get("caller")) if first.get("lead_session") else \
            {"agent": first.get("caller") if _can_lead(first.get("caller")) else None, "model": "", "title": ""}
        pieces, hist, last = [], [], 0.0
        for head in heads:
            runs = sorted([rid for rid, h in chains.items() if h == head], key=lambda x: shown[x].get("ts") or 0)
            latest = shown[runs[-1]]
            piece_run.update({x: latest["run_id"] for x in runs})     # P2-10: a receipt opens its piece
            title = (shown[head].get("label") if shown[head].get("label") and not str(shown[head]["label"]).startswith("q:")
                     else "") or _short(_brief_of(p.runs / head, rd)) or head
            pc = piece_of_run(rd, latest, verdicts.get(latest["run_id"]), now, title)
            pc["id"] = _sid(head)
            pc["test"] = any(is_test(shown[x], scratch) for x in runs)
            pc["usd"] = round(sum(_usd(shown[x]) for x in runs), 6)
            pc["rounds"] = len(runs)
            pieces.append(pc)
            for x in runs:
                hist += hist_of_run(shown[x], title)
                last = max(last, float(shown[x].get("ts") or 0) + sum(a.get("seconds") or 0 for a in shown[x].get("attempts") or []))
        tasks_by_root.setdefault(root, []).append({
            "id": _sid(key), "kind": "lead" if first.get("lead_session") else "run",
            "title": lead.get("title") or pieces[0]["title"],     # no lead title: its first piece's (never blank)
            "asked": min(float(shown[h].get("ts") or now) for h in heads), "last": last,
            "lead": {"agent": lead.get("agent"), "model": lead.get("model")}, "helpers": [],
            "spent": round(sum(x["usd"] for x in pieces), 6), "budget": None, "pieces": pieces, "ctl": [],
            "hist": sorted(hist, key=lambda h: h.get("ts") or 0)[-40:]})

    current = [{**x, "test": is_scratch(x.get("cwd"), scratch)} for x in leads(rd, mine)]
    by_session = {x["session"]: x for x in current}
    projects = []
    folders: dict[Path, list[Path]] = {}             # a shown project -> the folders whose records it holds
    for root, tasks in tasks_by_root.items():
        if tasks:
            folders.setdefault(top_of(root), []).append(root)
    for top, homes in folders.items():
        # newest first: the switch-lead panel and its command are for the folder of the latest work
        homes.sort(key=lambda r: -max(t["last"] or t["asked"] or 0 for t in tasks_by_root[r]))
        tasks = [t for r in homes for t in tasks_by_root[r]]
        for t in tasks:
            for pc in _walk(t["pieces"]):                # queue pieces: by their run (the lead pieces are set above)
                if "test" not in pc:
                    pc["test"] = bool(pc.get("run_id") in recs and is_test(recs[pc["run_id"]], scratch))
            t["test"] = all(pc["test"] for pc in t["pieces"])
            if t["kind"] == "lead":
                cur = by_session.get(t["id"])
                if cur:
                    t["helpers"] = cur["helpers"]
                    t["lead"]["model"] = t["lead"]["model"] or cur["model"]
        tasks.sort(key=lambda t: -(t["last"] or t["asked"] or 0))
        e = catalog.get(top) or next((catalog[r] for r in homes if r in catalog), None)
        try:
            sw = lead_switch(rd, homes[0], tasks)
        except Exception:  # noqa: BLE001 — an odd handoff file never breaks the page
            sw = {"current": None, "ctl": [], "periods": [], "switches": []}
        for t in tasks:
            extra = lead_hist(sw, t)
            if extra:
                t["hist"] = sorted(t["hist"] + extra, key=lambda h: h.get("ts") or 0)[-40:]
        projects.append({"id": _pid(top), "name": (e or {}).get("name") or top.name or str(top), "path": str(top),
                         "folders": [str(r) for r in homes if r != top],
                         "tasks": tasks[:30], "test": is_scratch(top, scratch) or all(t["test"] for t in tasks),
                         "rules": _rules(rd, e) if e else [], "level": _level(rd, e), "lead_switch": sw})
    projects.sort(key=lambda pr: -max(t["last"] or t["asked"] or 0 for t in pr["tasks"]))
    running = running_now(projects)
    quiet = sorted((e for root, e in catalog.items() if not proj and top_of(root) not in folders),
                   key=lambda e: -float(e.get("last_active") or 0))
    others = [{"name": e.get("name"), "path": e.get("path"), "last": e.get("last_active"),
               "summary": _short(e.get("summary") or ""), "test": is_scratch(e.get("path"), scratch)}
              for e in quiet[:12]]

    providers = set((cfg.get("providers") or {}).keys())
    week = [r for r in shown.values() if float(r.get("ts") or 0) >= now - 7 * 86400]   # a review is in its run's
    hard = [v for v in verdicts.values() if not v.get("soft")]
    workers = sorted({pc["worker"] for pr in projects for t in pr["tasks"] for pc in _walk(t["pieces"])
                     if pc.get("worker")} | {x["agent"] for x in current})
    from . import discuss, ways
    try:
        track = rd.every("track", 60, lambda: ways.track(p))      # H9: who is good at what (judged pieces)
    except Exception:  # noqa: BLE001 — the page still shows the rest
        track = {}
    talks = [{**discuss.view(d), "test": is_scratch(d.get("cwd"), scratch)} for d in discuss.recent(p, since)
             if not proj or (d.get("cwd") and shown_root(d["cwd"]) == top_of(proj))][:10]
    convs = []                                                # U2: the agents' boards, what waits for the person
    linked: dict[str, list[tuple[Path, dict]]] = {}           # a project's id -> its linked worktrees' boards
    for root in board_roots(rd, list(tasks_by_root), proj).values():
        try:
            c = conv_summary(rd, root, since, cfg, catalog.get(root), scratch)
        except Exception:  # noqa: BLE001 — an odd board never breaks the page
            c = None
        if c:
            top = top_of(root)
            if top != root:                   # its own board and replies, listed under its repository (#1174)
                c.update(group=_pid(top), name=f"{(catalog.get(top) or {}).get('name') or top.name} · {c['name']}")
                linked.setdefault(c["group"], []).append((root, c))
            convs.append(c)
    convs.sort(key=lambda c: -(c["last"] or 0))
    maps = []                                                 # P2-10: the home page, one map per project
    conv_of = {c["id"]: c for c in convs}
    real_by_root: dict[Path, list[dict]] = {}                 # a test or evaluation run is not the project's work
    for r in shown.values():
        if not is_test(r, scratch):
            real_by_root.setdefault(top_of(root_of(r)), []).append(r)
    for pr in projects:
        root = Path(pr["path"]).resolve()
        try:
            maps.append(project_map(rd, p, pr, real_by_root.get(root, []), verdicts,
                                    piece_run, conv_of.get(pr["id"]), talks, now - 7 * 86400, since,
                                    linked.get(pr["id"], [])))
        except Exception:  # noqa: BLE001 — the page still shows the rest
            continue
    from . import memsuggest
    try:                                                      # H5: notes that wait for the person's yes or no
        ranked = memsuggest.ranked(p)              # the first few only: the rules sift, the person judges
        sugs = [{k: s.get(k) for k in ("id", "kind", "text", "by", "source", "ts")} for s in ranked[:memsuggest.SHOW]]
        n_sugs = len(ranked)
    except Exception:  # noqa: BLE001 — the page still shows the rest
        sugs, n_sugs = [], 0
    from .demo import is_demo
    return {
        "v": 1, "generated": now, "lang": ui_lang(cfg), "poll_s": POLL_S, "beat_s": BEAT_S, "demo": is_demo(p),
        "unreadable_lines": sum(rd.skipped.values()),
        "billing": {"mode": billing["mode"]},
        "start": start_hint(),                   # what an empty overview tells a new user to do first
        "projects": projects, "running": running, "quota": quota_view(rd, quota_wait), "leads": current,
        "agents": workers,
        "maps": maps, "measured_ref": measured_ref(rd),
        "discussions": talks, "conversations": convs[:CONV_PROJECTS_MAX], "track": track, "track_min": ways.MIN_JUDGED, "suggestions": sugs,
        "suggestions_total": n_sugs, "others": others, "others_total": len(quiet),
        "month": month_view(rd, quota_wait), "inbox": _inbox(rd),
        "today": today_view(rd, shown.values(), cfg, scratch, now),
        "week": {"usd": round(sum(_usd(r) for r in week), 4),
                 "quota_units": round(sum(_quota_units(r, cfg) for r in week), 6),
                 "cash_usd": round(sum(_usd(r) for r in week if r.get("to") in providers or r.get("provider")), 4),
                 "runs": len(week), "verdicts": len(hard), "verdicts_needed": VERDICTS_TO_KNOW},
    }


def today_view(rd: Reader, records, cfg: dict, scratch: list, now: float) -> dict:
    """Recorded delegation totals by local start date, like the week's run totals (not lead conversations)."""
    day = time.localtime(now)
    start = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1))
    runs = [r for r in records if start <= float(r.get("ts") or 0) <= now and not is_test(r, scratch)]
    return {"date": time.strftime("%Y-%m-%d", day), "since": start, "until": now,
            "usd": round(sum(_usd(r) for r in runs), 4),
            "quota_units": round(sum(_quota_units(r, cfg) for r in runs), 6), "runs": len(runs),
            "waiting": waiting(rd.p, rd=rd), "scope": "delegated_runs", "basis": "run_start_local_date"}


def running_now(projects: list[dict]) -> list[dict]:
    """U4, the home page's "running now" strip: every piece whose run record says running (a queue item marked
    doing without a live run is not one), with its agent, time so far, tokens when the session file told us, and the
    stop button the piece already offers (its control, or for a stale run its act), addressed like any other button
    so the same prepare / confirm path runs it. Oldest first."""
    out = []
    for pr in projects:
        for t in pr["tasks"]:
            for pc in _walk(t["pieces"]):
                if not pc.get("live"):
                    continue
                btn, cmd = None, None
                for group, tag in (((pc.get("ctl") or []), "c"), (((pc.get("act") or {}).get("buttons") or []), "a")):
                    i = next((i for i, b in enumerate(group) if b.get("label") == "b_stop"), None)
                    if i is not None:
                        btn, cmd = f"{tag}{i}", group[i]["cmd"]
                        break
                out.append({"project": pr["id"], "task": t["id"], "piece": pc["id"], "run_id": pc.get("run_id"),
                            "title": pc.get("title") or t.get("title") or pc.get("run_id") or "",
                            "worker": pc.get("worker"), "model": pc.get("model") or "", "secs": pc.get("secs") or 0,
                            "tokens": pc.get("tokens") or None, "ts": pc.get("ts"),
                            "stale": ((pc.get("act") or {}).get("what") == "a_stale"), "btn": btn, "cmd": cmd,
                            "test": bool(pc.get("test"))})
    return sorted(out, key=lambda r: float(r.get("ts") or 0))


def _walk(pieces: list[dict]):
    for pc in pieces:
        yield pc
        yield from _walk(pc.get("children") or [])


def ui_lang(cfg: dict) -> str | None:
    v = (cfg.get("ui") or {}).get("lang")
    return v if v in ("zh", "en") else None


def run_detail(p: Paths, run_id: str) -> dict:
    """One run for the side panel's 'details': compact facts, no logs."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise ValueError("bad run id")
    from .delegate import compact
    from .ledger import load_run
    rec = load_run(p, run_id)
    cfg = load_config(p)
    out = compact(rec, cfg)
    out["cwd"], out["mode"], out["ts"] = rec.get("cwd"), rec.get("mode"), rec.get("ts")
    out["logs"] = str(p.runs / run_id)
    from . import ledger
    out["billing"] = {"mode": ledger.billing_config(cfg)["mode"]}
    booked = next((r for r in ledger.rows(p) if not r.get("type") and r.get("run_id") == run_id), None)
    out["quota_units"] = ledger.row_quota(booked) if booked is not None else _quota_units(rec, cfg)
    # Keep compact()'s existing annotated budget object as well as the new display fields.
    notices = _run_notices(rec)
    if out.get("max_usd"):
        notices["max_usd"] = out["max_usd"]
    out.update(notices)
    return out


# ------------------------------------------------------------------ P2-12: full run pages (separate from the compact side panel)
RUN_TEXT_MAX, RUN_EVENTS_MAX = 120_000, 1200
CHAT_TTL_S = 60
CHAT_COMMANDS = ("run", "say", "review", "discuss", "show")
CHAT_COPY_COMMANDS = ("run", "say", "discuss")


def _activity_ts(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) else _ts(value) if isinstance(value, str) else None


class RunUnreadable(FileNotFoundError):
    """The run's record is there but cannot be read (#1566): answered like a missing one, but not called missing."""


def _no_record(f: Path) -> FileNotFoundError:
    rid = f.parent.name
    try:
        f.stat()                         # not `exists`: since Python 3.14 that says no for a closed folder too
        there = True
    except (FileNotFoundError, NotADirectoryError):
        there = False
    except OSError:                      # a folder closed to this user: nothing says that it is not there
        there = True
    return RunUnreadable(ledger.cannot_read(rid)) if there else FileNotFoundError(f"no ccx run {rid!r}")


def _run_record(rd: Reader, rid: str) -> tuple[Path, dict]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", rid or ""):
        raise ValueError("bad run id")
    d = (rd.p.runs / rid).resolve()
    if d.parent != rd.p.runs.resolve():
        raise ValueError("bad run id")
    rec = rd.json_file(d / "run.json")
    if not isinstance(rec, dict):
        raise _no_record(d / "run.json")
    return d, {**rec, "run_id": rid}


def _run_text(d: Path, name: str, cap: int = RUN_TEXT_MAX) -> dict:
    f = d / name
    if f.resolve().parent != d.resolve():
        return {"text": "", "cut": False}
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            text = fh.read(cap + 1)
    except OSError:
        text = ""
    return {"text": text[:cap], "cut": len(text) > cap}


def _visible_brief(d: Path) -> str:
    brief = _run_text(d, "brief.md")["text"]
    if brief:
        return brief
    prompt = _run_text(d, "prompt.md")["text"]
    match = re.search(r"## Task\n(.*?)(?:\n## Finish|\Z)", prompt, re.S)
    return match.group(1).strip() if match else prompt


def _run_notices(rec: dict) -> dict:
    """Display facts from both old substitution records and newer explicit receipt fields."""
    attempts = rec.get("attempts") or []
    first = attempts[0] if attempts else {}
    fallback = rec.get("quota_fallback") or {}
    actual = rec.get("to") or rec.get("actual_agent") or (attempts[-1].get("agent") if attempts else None)
    requested = first.get("agent") or rec.get("requested_agent") or fallback.get("from") or actual
    moves = []
    for entry in [rec, *attempts]:
        old = entry.get("substituted_for")
        new = entry.get("rung") or entry.get("actual_agent") or entry.get("agent") or actual
        if old and new and old != new:
            # Both model-unavailable paths write substituted_for; it does not establish a quota cause.
            reason = entry.get("substitution_reason") or entry.get("dispatch_reason") or "unknown"
            move = {"from": old, "to": new, "reason": reason}
            if move not in moves:
                moves.append(move)
    reason = rec.get("substitution_reason") or rec.get("dispatch_reason")
    source, target = fallback.get("from") or requested, fallback.get("to") or actual
    if source and target and source != target:
        reason = "quota" if fallback or any(a.get("kind") == "quota" for a in attempts) else reason or "unknown"
        for move in moves:
            if str(move["from"]).split(":")[0] == source and str(move["to"]).split(":")[0] == target:
                if move["reason"] == "unknown":
                    move["reason"] = reason
                break
        else:
            moves.append({"from": source, "to": target, "reason": reason})
    return {"max_usd": rec.get("max_usd"), "review_error": (rec.get("review") or {}).get("error"),
            "requested_agent": requested, "actual_agent": actual, "substitutions": moves}


def _record_status(rec: dict) -> str:
    return "running" if rec.get("state") == "running" else rec.get("kind") or ("ok" if rec.get("ok") else (
        (rec.get("result") or {}).get("status") or rec.get("state") or "unknown"))


def _run_row(rd: Reader, rec: dict) -> dict:
    atts = rec.get("attempts") or []
    last = atts[-1] if atts else {}
    root = shown_root(rec.get("cwd"))
    ts = _activity_ts(rec.get("ts")) or 0
    seconds = sum(float(a.get("seconds") or 0) for a in atts)
    running = rec.get("state") == "running"
    if running and ts:
        seconds = max(seconds, time.time() - ts)
    status = _record_status(rec)
    notices = _run_notices(rec)
    display_status = status
    if not running:
        if notices["max_usd"]:
            display_status = "max_usd"
        elif notices["review_error"]:
            display_status = "review_error"
    d = rd.p.runs / rec["run_id"]
    task = _visible_brief(d)
    return {"run_id": rec["run_id"], "ts": ts, "project": _pid(root) if root else None,
            "headline": leadview.record_headline(rec),
            "project_name": root.name if root else "", "from": rec.get("caller"), "to": rec.get("to"),
            "rung": last.get("rung") or rec.get("first_rung"), "task": _short(task or rec.get("label") or ""),
            "status": display_status, "display_status": display_status, "running": running, "usd": _usd(rec), "seconds": seconds,
            "summary": _short((rec.get("result") or {}).get("summary") or rec.get("error") or ""),
            "kind": rec.get("kind"), "href": f"/runs/{rec['run_id']}", **notices}


def _cached_run_row(rd: Reader, f: Path) -> dict:
    def stamp(path):
        try:
            st = path.stat()
            return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
        except OSError:
            return None
    key = tuple(stamp(path) for path in (f, f.parent / "brief.md", f.parent / "prompt.md"))
    hit = rd._run_rows.get(f)
    if hit is None or hit[0] != key:
        _, rec = _run_record(rd, f.parent.name)
        hit = rd._run_rows[f] = key, _run_row(rd, rec)
    row = dict(hit[1])
    if row["running"] and row["ts"]:
        row["seconds"] = max(row["seconds"], time.time() - row["ts"])
    return row


def runs_view(rd: Reader, project: str = "", status: str = "", date: str = "", until: str = "",
              page: int = 0, limit: int = 200) -> dict:
    """All saved runs, including live and internal ones. Filters never hide a running record by age."""
    rows, projects, unread = [], {}, 0
    for f in rd.p.runs.glob("*/run.json"):
        try:
            row = _cached_run_row(rd, f)
        except RunUnreadable:                    # whose and from when is not known: counted, whatever the filter
            unread += 1
            continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        projects[row["project"]] = row["project_name"]
        day = time.strftime("%Y-%m-%d", time.localtime(row["ts"])) if row["ts"] else ""
        if project and project != row["project"]:
            continue
        if status and status not in (row["status"], row["display_status"]):
            rec = rd.json_file(f)
            if not isinstance(rec, dict) or status != _record_status(rec):
                continue
        if date and day < date or until and day > until:
            continue
        rows.append(row)
    rows.sort(key=lambda r: (r["ts"], r["run_id"]), reverse=True)
    limit = max(1, min(200, limit))
    total = len(rows)
    page = max(0, min(page, max(0, (total - 1) // limit)))
    return {"runs": rows[page * limit:(page + 1) * limit], "total": total, "page": page, "page_size": limit,
            "has_next": (page + 1) * limit < total, "has_previous": page > 0, "unreadable": unread,
            "projects": [{"id": k, "name": v} for k, v in projects.items() if k], "poll_s": 5}


def _activity_lines(state: dict, line: str) -> dict:
    from .reqstats import activity_event
    try:
        e = json.loads(line)
        if isinstance(e, dict):
            added = activity_event(e, state["tools"])
            for item in added:
                item["seq"] = state["count"]
                state["count"] += 1
            state["events"].extend(added)
            state["events"] = state["events"][-RUN_EVENTS_MAX:]
    except (ValueError, TypeError, AttributeError, RecursionError):
        pass                                  # incomplete / non-JSON stderr is not an invented event
    return state


def run_activity(rd: Reader, d: Path, rec: dict, after: int = 0, source: str = "") -> dict:
    files = sorted({*d.glob("events.*.log"), *d.glob("stream*.jsonl"), *d.glob("stderr.*.log")})
    files = [f for f in files if f.resolve().parent == d.resolve()]
    # While it runs, the tool's own session is the source: unlike exec stdout it dates every event.
    session_source = False
    if rec.get("state") == "running" and rec.get("session_id"):
        cli = cli_of(rec.get("to"), rd.cfg())
        sid = str(rec["session_id"])
        if cli in ("codex", "claude") and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", sid):
            f = _session_file(rd, cli, sid)
            if f:
                files = [f]
                session_source = True
    events = []
    generations = []
    for f in files:
        st = rd.lines(f, _activity_lines, {"events": [], "tools": {}, "count": 0})
        generations.append([str(f), (rd._tail.get((f, _activity_lines.__name__)) or {}).get("source")])
        for e in st["events"]:
            if session_source:
                event_time, since = _activity_ts(e.get("ts")), _activity_ts(rec.get("ts"))
                if event_time is not None and since is not None and event_time < since:
                    continue
                if event_time is None and (rec.get("resumed_from") or rec.get("continued")):
                    continue                    # an undated historical session row cannot be assigned to this run
            events.append({**e, "id": f"{f.name}:{e['seq']}", "source": f.name})
    # Timestamps are absent in some exec versions. Keep source order there and say unknown in the page.
    if events and all(_activity_ts(e.get("ts")) is not None for e in events):
        events.sort(key=lambda e: _activity_ts(e["ts"]))
    events = events[-RUN_EVENTS_MAX:]
    key = hashlib.sha1(json.dumps([generations, rec.get("ts") if session_source else None]).encode()).hexdigest()[:16]
    # Include the first retained id so a capped/replaced file resets a client's cursor instead of losing rows.
    key += ":" + (events[0]["id"] if events else "empty")
    reset = source != key or after < 0 or after > len(events)
    return {"events": events[0 if reset else after:], "cursor": len(events), "source": key, "reset": reset,
            "limit": RUN_EVENTS_MAX}


def full_run(rd: Reader, rid: str, after: int = 0, source: str = "") -> dict:
    from .reqstats import run_fields
    d, rec = _run_record(rd, rid)
    check = rec.get("check") or {}
    review = rec.get("review") or {}
    fixes = []
    try:
        history = json.loads(_run_text(d, "repair-rounds.json")["text"] or "[]")
        if isinstance(history, list):
            fixes.extend({"round": item.get("round"), "summary": _clip(item.get("summary"), 2000),
                          "kind": item.get("kind"), "run_id": None} for item in history[:20] if isinstance(item, dict))
    except ValueError:
        pass
    for f in rd.p.runs.glob("*/run.json"):
        r = rd.json_file(f)
        if isinstance(r, dict) and (r.get("review_of") == rid or
                                    (r.get("resumed_from") == rid and r.get("review_round"))):
            fixes.append({"run_id": r.get("run_id"), "kind": r.get("kind"),
                          "summary": _clip((r.get("result") or {}).get("summary"), 2000)})
    for key in ("fix_run", "fix_run_id", "fix_round"):
        fix = review.get(key) or rec.get(key)
        if isinstance(fix, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", fix) and not any(x["run_id"] == fix for x in fixes):
            try:
                _, r = _run_record(rd, fix)
                fixes.append({"run_id": fix, "kind": r.get("kind"), "summary": (r.get("result") or {}).get("summary")})
            except FileNotFoundError:
                pass
    units = rec.get("quota_units")
    if units is None:
        vals = [a["quota_units"] for a in rec.get("attempts") or [] if a.get("quota_units") is not None]
        units = sum(vals) if vals and all(isinstance(x, (float, int)) for x in vals) else vals or None
    if units is None:
        rows = rd.records(rd.p.ledger, ledger.read_row)
        units = next((r.get("quota_units") for r in reversed(rows) if r.get("run_id") == rid
                      and r.get("quota_units") is not None), None)
    return {**_run_row(rd, rec),
            "dispatch": {"brief": {"text": _visible_brief(d), "cut": _run_text(d, "brief.md")["cut"]}, "context": _run_text(d, "shared-context.md"),
                         "prompt": _run_text(d, "prompt.md")},
            "activity": run_activity(rd, d, rec, after, source),
            "checks": {**(check_view(check) or {}), "covers": check.get("covers"),
                       "basis_changed": check.get("basis_changed", (check.get("covers") or {}).get("basis_changed")),
                       "added_to": check.get("added_to", (check.get("covers") or {}).get("added_to"))},
            "review": {"by": review.get("by"), "verdict": review.get("verdict"),
                       "error": review.get("error"), "skipped": review.get("skipped"),
                       "summary": review.get("summary"), "issues": review.get("issues_full") or review.get("issues") or [],
                       "notes": review.get("notes") or [],
                       "fixes": fixes, "round": rec.get("review_round")},
            "receipt": {"requests": None, "prefix_tokens": None, "first_input": None,
                        "headline": leadview.record_headline(rec), "ok": rec.get("ok"),
                        **_run_notices(rec),
                        **run_fields(rec.get("attempts") or []), "usd": _usd(rec), "quota_units": units,
                        "kind": rec.get("kind"), "via": rec.get("via") or next((r.get("via") for r in reversed(
                            rd.records(rd.p.ledger, ledger.read_row)) if r.get("run_id") == rid and r.get("type") == "ui_command"), None),
                        "seconds": _run_row(rd, rec)["seconds"],
                        "show": f"ccx show {rid}", "diff": f"/api/judge/{rid}", "undo": f"ccx undo {rid}"}}


# ------------------------------------------------------------------ U1: is the sub-agent's work right? (the card)
JUDGE_DIFF_MAX = 60_000       # bytes of diff the card gets; beyond, it says "truncated"
JUDGE_FILES_MAX = 300         # file names on either side
JUDGE_TEXT_MAX = 2000         # the agent's own verification text
TAIL_MAX = 800                # the check's last output (run_check keeps the same)
JUDGE_EXCLUDE_MAX = 200       # pre-existing untracked files left out of the diff by name
GIT_TIMEOUT_S = 20
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _clip(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


def check_view(c: dict | None) -> dict | None:
    """What ccx ran after the sub-agent said it was done: the command, its exit, the last output, and ccx's notes on
    it (broken, weak, ran on an unchanged tree). Plain data; the page escapes it."""
    if not c:
        return None
    return {"cmd": c.get("cmd"), "passed": c.get("passed"), "exit": c.get("exit"),
            "tail": str(c.get("tail") or "")[-TAIL_MAX:], "broken": c.get("broken") or None,
            "weak": c.get("weak") or None, "unchanged_tree": bool(c.get("unchanged_tree")),
            "reason": c.get("reason") or None,
            **{k: c[k] for k in ("stopped", "started") if k in c}}


def _read_json(f: Path):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _git_read(repo: str, args: list[str], cap: int) -> tuple[bytes, bool, bool]:
    """(output, truncated, ok) of one read-only git command in `repo`: at most `cap` bytes are kept, then git is
    stopped. No pager, no prompt, no optional locks (git diff takes no lock on the index then), no window."""
    import subprocess
    from .winproc import CREATE_NO_WINDOW
    env = real_objects({**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat",
                        "PAGER": "cat"})
    flags = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        proc = subprocess.Popen([exe_path("git"), "-C", repo, "-c", "core.quotepath=off", "--no-pager", *args],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, **flags)
    except OSError:
        return b"", False, False
    timer = threading.Timer(GIT_TIMEOUT_S, proc.kill)
    timer.start()
    try:
        data = proc.stdout.read(cap + 1)
        truncated = len(data) > cap
        if truncated:
            proc.kill()
        proc.stdout.close()
        rc = proc.wait(GIT_TIMEOUT_S)
    except Exception:  # noqa: BLE001 — a hung or odd git gives the card a note, not a 500
        proc.kill()
        return b"", False, False
    finally:
        timer.cancel()
    return data[:cap], truncated, truncated or rc == 0


def _said_path(f: str, cwd: str | None, repo: str) -> list[str]:
    """The spellings a file name the sub-agent reported may have in git's terms (relative to the repo top, forward
    slashes): as given, and with the run's subfolder in front when it ran in one. A string operation only: the name
    is never opened or resolved (an absolute name like //host/share/x would make Windows reach that host), only the
    repo and cwd, which ccx itself wrote, are resolved. A name outside the repo comes back as given."""
    s = str(f).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    if s.startswith("//"):                            # UNC or network name: never ours, never touched
        return [s]
    top = _resolved(repo).as_posix().rstrip("/")
    fold = (lambda x: x.casefold()) if os.name == "nt" else (lambda x: x)
    if PureWindowsPath(s).drive or s.startswith("/"):
        norm = posixpath.normpath(s)
        if fold(norm).startswith(fold(top) + "/"):
            return [norm[len(top) + 1:]]
        return [s]
    out = [posixpath.normpath(s)]
    if cwd:
        sub = _resolved(cwd).as_posix().rstrip("/")
        if fold(sub).startswith(fold(top) + "/"):
            out.insert(0, posixpath.normpath(f"{sub[len(top) + 1:]}/{s}"))
    return out


def judge(p: Paths, run_id: str) -> dict:
    """The decision card's evidence for one run, read only from that run's own records under <hub>/ccx/runs/<id>:
    what the agent says (summary, verification, the files it names), what ccx ran (the check, its exit and last
    output), and the change itself, from ccx's own snapshots: undo.json's base (the tree before the run, a chain's
    first one for a fix round) to end.json's full tree (new files included) or else undo.json's `after` tree (tracked
    files; new untracked files by name only). Never a diff against the live working tree; only `git diff` of two
    object ids, which changes nothing. Old runs without snapshots get a note and the page keeps today's view."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise ValueError("bad run id")
    runs = p.runs.resolve()
    run_dir = (p.runs / run_id).resolve()
    if run_dir.parent != runs:
        raise ValueError("bad run id")
    rec, _ = ledger.look_record(run_dir / "run.json", ledger.SHOW_WAIT)
    if rec is None:
        raise _no_record(run_dir / "run.json")
    res = rec.get("result") or {}
    said = [str(x) for x in (res.get("files_changed") or []) if str(x).strip()][:JUDGE_FILES_MAX]
    out = {"run_id": run_id,
           "says": {"summary": _clip(res.get("summary") or rec.get("error"), JUDGE_TEXT_MAX),
                    "verification": _clip(res.get("verification"), JUDGE_TEXT_MAX), "files": said},
           "ran": check_view(rec.get("check")),
           "changed": None, "diff": None, "truncated": False, "mismatch": None, "untracked_before": [],
           "note": None, "chain_from": None, "source": None}
    if rec.get("state") == "running":
        out["note"] = "j_running"
        return out
    snap = _read_json(run_dir / "undo.json")
    if not isinstance(snap, dict) or not snap.get("base"):
        out["note"] = "j_read_only" if rec.get("mode") == "read" else "j_no_snapshot"
        return out
    end = _read_json(run_dir / "end.json")
    after = snap.get("after") if isinstance(snap.get("after"), dict) else {}
    base = str(snap.get("base") or "")
    if isinstance(end, dict) and _OID.fullmatch(str(end.get("tree") or "")):
        end_tree, out["source"] = str(end["tree"]), "end"
    elif _OID.fullmatch(str(after.get("tree") or "")):
        end_tree, out["source"] = str(after["tree"]), "after"
    else:
        out["note"] = "j_no_end"
        return out
    repo = str(snap.get("repo") or "")
    if not _OID.fullmatch(base) or not repo or not Path(repo).is_dir():
        out["note"] = "j_repo_gone"
        return out
    out["chain_from"] = snap.get("chain_from")
    # only the lists the card uses (`after`'s only without end.json); a missing or null one is empty (#964, #978)
    used = [snap.get("untracked"), after.get("untracked") if out["source"] == "after" else None]
    lists = [_names_of([] if v is None else v) for v in used]
    if None in lists:
        out["note"] = "j_bad_record"
        return out
    before_untracked, now_untracked = lists
    raw, _, ok = _git_read(repo, ["diff", "--name-status", "-z", "--no-renames", base, end_tree], 1_000_000)
    if not ok:
        out["note"] = "j_repo_gone"
        return out
    bits = raw.decode("utf-8", errors="replace").split("\0")
    changed, was_untracked = [], []
    for st, path in zip(bits[0::2], bits[1::2]):
        if not st:
            continue
        if out["source"] == "end" and st == "A" and path in before_untracked:
            was_untracked.append(path)                # there before the run, untracked: can't tell if it changed
            continue
        changed.append({"path": path, "status": st[:1]})
    if out["source"] == "after":                       # new untracked files: names only (contents not snapshotted)
        changed += [{"path": x, "status": "?"} for x in sorted(now_untracked - before_untracked)]
        was_untracked += sorted(now_untracked & before_untracked)  # untracked before and after: can't tell
        if now_untracked - before_untracked:
            out["note"] = "j_untracked_names"
    out["changed"] = changed[:JUDGE_FILES_MAX]
    out["untracked_before"] = sorted(was_untracked)[:JUDGE_FILES_MAX]
    spec = []
    if was_untracked and out["source"] == "end":     # the `after` tree holds no untracked file: nothing to exclude
        if len(was_untracked) <= JUDGE_EXCLUDE_MAX:
            spec = ["--", ".", *[f":(exclude,literal){x}" for x in was_untracked]]
        else:
            out["note"] = "j_untracked_many"
    diff, cut, ok = _git_read(repo, ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", base,
                                     end_tree, *spec], JUDGE_DIFF_MAX)
    if ok:
        out["diff"], out["truncated"] = diff.decode("utf-8", errors="replace"), cut
    fold = (lambda s: s.casefold()) if os.name == "nt" else (lambda s: s)
    real = {fold(c["path"]): c["path"] for c in changed}
    skip = {fold(x) for x in was_untracked}
    named, extra = set(), []
    for f in said:                                     # a name counts if any of its spellings is a real change
        keys = [fold(x) for x in _said_path(f, rec.get("cwd"), repo)]
        hit = [k for k in keys if k in real or k in skip]
        named.update(hit[:1])
        if not hit:
            extra.append(f)
    missing = [v for k, v in real.items() if k not in named]
    if extra or missing:
        out["mismatch"] = {"said_not_changed": extra[:JUDGE_FILES_MAX], "changed_not_said": missing[:JUDGE_FILES_MAX]}
    return out


# ------------------------------------------------------------------ U2 / I1: the agents' conversation (the board)
SAY_MAX = 4000                # characters of one reply from the page; longer is refused (never cut)
SAY_BODY_MAX = 64_000         # bytes of the JSON body that carries it (escapes included)
CONV_PROJECTS_MAX = 30        # projects with a board in /api/data
CONV_TODOS_MAX = 40           # to-dos of one project in /api/data
CONV_THREADS_MAX = 40         # threads in /api/conv, newest first
CONV_MSGS_MAX = 80            # the latest messages of one thread
CONV_MSG_CHARS = 6000         # one message's text on the page; longer is cut there and marked (the board keeps it)
CONV_TOTAL_CHARS = 400_000    # all the text of one /api/conv answer
CONV_FIELD = 120              # from / to / via / thread names as shown (a thread's exact name goes as `key`)
_PID = re.compile(r"p[0-9a-f]{10}")


def board_entries(rd: Reader, root: Path) -> list[dict]:
    """The project's board, read from where the last read stopped (it is append-only). Never written here."""
    return rd.records(board.journal(root), board.read_entry)


def _humans(rd: Reader, root: Path) -> dict:
    h = rd.json_file(root / ".ccx" / "board.humans.json")
    return {k: v for k, v in h.items() if isinstance(v, int)} if isinstance(h, dict) else {}


def _max_machine(cfg: dict) -> int:
    try:
        return int((cfg.get("board") or {}).get("max_machine_turns", board.MAX_MACHINE))
    except (TypeError, ValueError):
        return board.MAX_MACHINE


def _board_ts(s) -> float | None:
    """board.jsonl's `ts` (local time, %Y-%m-%dT%H:%M:%S) as seconds."""
    try:
        return time.mktime(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return None


def _field(v) -> str:
    return _clip(v if isinstance(v, str) else "" if v is None else str(v), CONV_FIELD)


def board_roots(rd: Reader, roots: list[Path], proj: Path | None) -> dict[str, Path]:
    """The projects whose board the page reads: the ones it shows and the `ccx projects` catalog (with --project only
    that one and its linked worktrees shown), each with a board file. Nothing else is ever opened."""
    out: dict[str, Path] = {}
    for r in ([proj, *roots] if proj else [*roots, *_catalog(rd)]):
        if r is not None and board.journal(r).exists():
            out.setdefault(_pid(r), r)
    return out


def _waits(rd: Reader, root: Path, es: list[dict], cfg: dict) -> list[dict]:
    try:
        return board.waiting_on_person(es, _humans(rd, root), _max_machine(cfg))
    except Exception:  # noqa: BLE001 — an odd line never breaks the page
        return []


def conv_summary(rd: Reader, root: Path, since: float, cfg: dict, entry: dict | None,
                 scratch: list[Path]) -> dict | None:
    """One project's board for /api/data: counts, and the to-dos (U2) — a thread stopped by the machine-message cap,
    a message that asks the person — each with the message's first line and the thread to open."""
    es = board_entries(rd, root)
    if not es:
        return None
    by_id = {e["id"]: e for e in es}
    todos = []
    for w in _waits(rd, root, es, cfg):
        e = by_id.get(w["id"]) or {}
        ts = _board_ts(e.get("ts"))
        if ts is not None and ts < since:              # old: the to-do list is about now (the thread still shows)
            continue
        todos.append({"kind": w["kind"], "thread": _field(w["thread"]), "key": str(w["thread"]), "id": w["id"],
                      "run": w["run"], "from": _field(e.get("from")), "ts": ts, "text": _short(str(e.get("text") or "")),
                      "reply_version": rd.draft_version(e)})
    todos.sort(key=lambda x: -x["id"])
    return {"id": _pid(root), "name": (entry or {}).get("name") or root.name or str(root), "path": str(root),
            "threads": len({str(e.get("thread")) for e in es}), "messages": len(es),
            "last": _board_ts(es[-1].get("ts")), "todos": todos[:CONV_TODOS_MAX],
            "test": is_scratch(root, scratch)}


def _reply_address(parent: dict) -> str:
    """Whom a reply to `parent` goes to: its writer, or everyone when the person wrote it (as `ccx reply`)."""
    frm = str(parent.get("from") or "")
    return frm if board.vendor_of(frm) != "user" else "all"


def conversation(rd: Reader, root: Path, cfg: dict, pid: str, name: str) -> dict:
    """/api/conv/<project>: the board's threads, newest first, each message with who, when, to whom and its text
    (data written by agents: the page escapes it). Capped: CONV_THREADS_MAX threads, the last CONV_MSGS_MAX messages
    of each, CONV_MSG_CHARS per message and CONV_TOTAL_CHARS in all, each cut marked."""
    es = board_entries(rd, root)
    waits = _waits(rd, root, es, cfg)
    stuck = {w["thread"]: w["run"] for w in waits if w["kind"] == "stuck"}
    asks = {w["id"] for w in waits if w["kind"] == "asks"}
    by: dict[str, list[dict]] = {}
    for e in es:
        if e.get("kind") == "run":
            continue
        by.setdefault(str(e.get("thread")), []).append(e)
    order = sorted(by, key=lambda th: -by[th][-1]["id"])
    used, threads = 0, []
    for th in order[:CONV_THREADS_MAX]:
        msgs = by[th]
        last = msgs[-1]
        item = {"thread": _field(th), "key": th, "n": len(msgs), "last": _board_ts(last.get("ts")), "stuck": th in stuck,
                "run": stuck.get(th, 0), "asks": [e["id"] for e in msgs if e["id"] in asks],
                "reply": {"id": last["id"], "to": _field(_reply_address(last))},
                "more": max(0, len(msgs) - CONV_MSGS_MAX), "clipped": False, "messages": []}
        for e in msgs[-CONV_MSGS_MAX:]:
            if used >= CONV_TOTAL_CHARS:
                item["clipped"] = True
                break
            text = str(e.get("text") or "")
            shown = text[:min(CONV_MSG_CHARS, CONV_TOTAL_CHARS - used)]
            used += len(shown)
            rt = e.get("reply_to")
            item["messages"].append({
                "id": e["id"], "ts": _board_ts(e.get("ts")), "from": _field(e.get("from")),
                "who": _field(board.vendor_of(str(e.get("from") or ""))), "to": _field(e.get("to")),
                "via": _field(e.get("via")), "reply_to": rt if isinstance(rt, int) and not isinstance(rt, bool) else None,
                "text": shown, "cut": len(shown) < len(text), "chars": len(text), "asks": e["id"] in asks,
                "remote": bool(e.get("remote")), "kind": e.get("kind"), "run_id": e.get("run_id"),
                "phase": e.get("phase")})
        threads.append(item)
    notices = [{"kind": "run", "run_id": _field(e.get("run_id")), "phase": e.get("phase"),
                "text": _clip(e.get("text"), CONV_MSG_CHARS), "ts": _board_ts(e.get("ts")), "via": _field(e.get("via"))}
               for e in es if e.get("kind") == "run"][-80:]
    return {"project": {"id": pid, "name": name, "path": str(root)}, "threads": threads, "threads_total": len(by),
            "run_messages": notices,
            "max_machine": _max_machine(cfg), "say_max": SAY_MAX, "generated": time.time()}


# ------------------------------------------------------------------ U7: the switch-lead button's command and answer
def handoff_argv(p: Paths, argv: list[str], by: str) -> tuple[list[str], str | None]:
    """The handoff button's argv, with `--from-transcript <current lead> --no-model` when that lead's session file for
    the project folder exists (the handoff is then assembled by code from it, never by a model: the page spends
    nothing); and that file, or None."""
    if by not in sessions.readable() or "--cwd" not in argv:
        return argv, None
    i = argv.index("--cwd")
    root = Path(argv[i + 1])
    try:
        from . import ledger, transcript
        mine = {s for r in ledger.rows(p) for s in [r.get("session_id"), *(r.get("sessions") or [])] if s}
        f = transcript.find_session(by, root, mine)
    except Exception:  # noqa: BLE001 — no session file found: a handoff without the transcript
        f = None
    if not f:
        return argv, None
    return [*argv[:i], "--from-transcript", by, "--no-model", *argv[i:]], str(f)


def handoff_result(argv: list[str], out: str) -> dict | None:
    """What the page shows after the handoff ran: the file and the one line to give the incoming lead (`paste`, from
    `ccx handoff`'s JSON; else the project's newest handoff file and the same line)."""
    to = argv[argv.index("--to") + 1] if "--to" in argv else ""
    root = Path(argv[argv.index("--cwd") + 1]) if "--cwd" in argv else None
    try:
        got = json.loads(out[out.index("{"):]) if "{" in out else None
    except ValueError:
        got = None
    from .commands.memory import SHOWN_AT_START, paste_line
    if isinstance(got, dict) and got.get("handoff"):
        # `note` is set when no text went in: a blank template the person must fill in before giving the line
        return {"file": str(got["handoff"]), "paste": str(got.get("paste") or ""), "to": to,
                "root": str(root or ""), "from_transcript": got.get("from_transcript"),
                "blank": bool(got.get("note")), "shown_at_start": to in SHOWN_AT_START}
    if root is None:
        return None
    from .project import _order
    d = root / ".ccx" / "handoffs"
    files = sorted(d.glob("*.md"), key=_order) if d.is_dir() else []
    if not files:
        return None
    return {"file": str(files[-1]), "paste": paste_line(to, files[-1].relative_to(root).as_posix()),
            "to": to, "root": str(root), "from_transcript": None, "blank": False, "shown_at_start": to in SHOWN_AT_START}


# ------------------------------------------------------------------ running a button's ccx command (K6)
def _left_over(stdout: str) -> str:
    """What a command that did its work says is still to do (#1629): exit 0 alone would read as "all of it"."""
    try:
        got = json.loads(stdout)
    except (ValueError, RecursionError):
        return ""
    late = [got.get(k) for k in ("not_updated", "not_merged")] if isinstance(got, dict) else []
    return " ".join(str(x[k]).rstrip(".") + "." for x in late if isinstance(x, dict) for k in ("why", "next") if x.get(k))


def execute(p: Paths, argv: list[str], background: bool) -> dict:
    """Run one ccx command a button offers: this copy of ccx, an argument list (no shell), no console window.
    One that records something runs now and its answer comes back; one that starts a sub-agent runs in the
    background (its run record shows on the page). Each is one line in <hub>/ccx/ui-actions.jsonl."""
    import subprocess
    from .config import ccx_argv
    from .winproc import BACKGROUND, CREATE_NO_WINDOW
    if _op(argv) is None:                            # the last guard: only RUNS commands, whatever called this
        raise ValueError("not a command the page may run")
    real = [*ccx_argv(), *argv[1:]]
    log = p.state / "ui-actions.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    row = {"ts": time.time(), "argv": argv[1:], "background": background}
    if background:
        out_f = p.state / "ui-actions" / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.log"
        out_f.parent.mkdir(parents=True, exist_ok=True)
        with open(out_f, "wb") as fh:
            proc = subprocess.Popen(real, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                                    close_fds=True, cwd=str(p.state), **BACKGROUND)
        out = {"started": True, "pid": proc.pid, "log": str(out_f)}
    else:
        flags = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            r = subprocess.run(real, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=90, cwd=str(p.state), **flags)
            out = {"exit": r.returncode, "out": (r.stdout or "")[-1500:], "err": (r.stderr or "")[-600:]}
            if left := _left_over(r.stdout or ""):
                out["left"] = left
        except subprocess.TimeoutExpired:
            out = {"exit": None, "out": "", "err": "still running after 90 s"}
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**row, **{k: out.get(k) for k in ("exit", "started", "pid")}}) + "\n")
    out["ok"] = bool(out.get("started")) or out.get("exit") == 0
    return out


# ------------------------------------------------------------------ P2-11: deterministic dialogue commands, never a shell
def _chat_words(text: str) -> list[str]:
    """Identify the original operation before expanding any UI shorthand."""
    import shlex
    if not isinstance(text, str) or not text.strip() or len(text) > SAY_MAX or "\0" in text:
        raise ValueError(f"text: 1..{SAY_MAX} characters, no NUL")
    text = text.strip()
    return shlex.split(text)[1:] if text.startswith("ccx ") else ["run", text]


def chat_argv(text: str, root: Path, rd: Reader, *, copy_only=False) -> list[str]:
    """A deliberately small UI grammar. Text becomes ONE task argument; flags have explicit allowlists.

    No arbitrary cwd, file-input, check/shell command, autonomy override, stop/undo/resume, or CLI abbreviation.
    The installed CLI has no `review` verb: that UI shorthand previews an ordinary read-only run instead.
    """
    words = _chat_words(text)
    # The review shorthand writes a brief file. Refuse it before building any arguments.
    if copy_only and words[0] not in CHAT_COPY_COMMANDS:
        raise ValueError("no manual command for this request")
    return _chat_words_argv(words, root, rd)


def role_chat_argv(want: dict, root: Path, rd: Reader) -> list[str]:
    """Structured role requests never tokenize the task; the existing UI flag allowlist still applies."""
    if set(want) - {"project", "role", "task", "mode"}:
        raise ValueError("role request: only project, role, task and mode are allowed")
    task, name, mode = want.get("task"), want.get("role"), want.get("mode")
    if not isinstance(task, str) or not task.strip() or len(task) > SAY_MAX or "\0" in task:
        raise ValueError(f"task: 1..{SAY_MAX} characters, no NUL")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name):
        raise ValueError("role: select a configured role")
    if mode is not None and mode not in ("read", "write"):
        raise ValueError("mode: read or write")
    return _chat_words_argv(["run", "--role", name, *(["--mode", mode] if mode else []), "--", task], root, rd)


def _role_mode(role: dict, task: str) -> dict:
    from .modes import resolve_mode
    configured = (role.get("effective_defaults") or role.get("defaults") or {}).get("mode")
    if configured:
        return {"mode": configured, "source": "role", "why": "role default", "evidence": ""}
    inferred = resolve_mode(None, task)
    # Keep the UI's conservative read default for an ambiguous task, but share the CLI's edit-verb inference.
    if inferred["source"] == "default":
        return {"mode": "read", "source": "default", "why": "no edit verb: UI default read", "evidence": ""}
    evidence = re.search(r"\((.*?)\)", inferred["why"])
    return {**inferred, "evidence": evidence.group(1) if evidence else ""}


def _chat_words_argv(words: list[str], root: Path, rd: Reader) -> list[str]:
    if not words or words[0] not in CHAT_COMMANDS:
        raise ValueError("allowed: ccx run, say, review, discuss, show")
    op, args = words[0], words[1:]
    if op in ("show", "review"):
        if len(args) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args[0]):
            raise ValueError(f"ccx {op}: one run id")
        d, rec = _run_record(rd, args[0])
        if op == "show":
            return ["ccx", "show", args[0]]
        home = project_root(rec.get("cwd"))       # the review runs in the folder of the run it is about
        if home is None or shown_project(home) != shown_project(root.resolve()):
            raise ValueError("review: select the run's project")
        brief = _visible_brief(d)
        snapshot = judge(rd.p, args[0])
        if snapshot.get("note") == "j_bad_record":      # no paid review without the diff it is about
            raise ValueError(_record_unreadable(args[0]))
        # Keep the complete, server-generated review material in the reviewed run's record. Even the capped
        # snapshot diff can exceed Windows' CreateProcess command-line limit; only this short path goes in argv.
        material = (f"Review run {args[0]} against its task. Report [must]/[should] issues; do not edit.\n"
                    f"Task:\n{brief}\nReported result:\n{json.dumps(rec.get('result'), ensure_ascii=False)}\n"
                    f"Recorded snapshot diff (missing means unknown):\n{snapshot.get('diff') or snapshot.get('note')}")
        brief_file = d / f"ui-review-{secrets.token_hex(8)}.md"
        brief_file.write_text(material, encoding="utf-8")
        return ["ccx", "run", "--from", "user", "--cwd", str(home), "--mode", "read", "--review", "off",
                "--brief-file", str(brief_file)]
    allowed = {"run": {"--to", "--tier", "--model", "--effort", "--mode", "--review", "--budget", "--label", "--role"},
               "say": {"--to", "--thread"}, "discuss": {"--with", "--rounds", "--tier"}}[op]
    flags, body, used = [], [], set()
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            body.extend(args[i + 1:])
            break
        if arg.startswith("-"):
            if arg not in allowed or arg in used or i + 1 >= len(args):
                raise ValueError(f"unsupported or repeated UI option: {arg}")
            val = args[i + 1]
            if val.startswith("-") or "\0" in val:
                raise ValueError(f"a value for {arg}")
            if arg == "--to" and val not in (*agents.NAMES, "auto", "all", *_ui_providers(rd)):
                raise ValueError("unknown destination")
            if arg == "--role":
                from . import roles
                roles.get(rd.p, root, val, load_config(rd.p))
            if arg == "--to" and op == "say":
                board.norm(val, allow_all=True)
            enums = {"--mode": ("read", "write"), "--review": ("auto", "on", "off"),
                     "--tier": ("auto", "T0", "T1", "T2", "T3", "T4"),
                     "--effort": ("low", "medium", "high", "xhigh", "max", "ultra")}
            if arg in enums and val not in enums[arg]:
                raise ValueError(f"invalid {arg}")
            if arg == "--budget" and (not re.fullmatch(r"\d+(?:\.\d+)?", val) or float(val) <= 0):
                raise ValueError("budget: a positive number")
            if arg == "--rounds" and val not in ("1", "2", "3"):
                raise ValueError("rounds: 1..3")
            if arg == "--with" and any(x not in (*agents.NAMES, *_ui_providers(rd)) for x in val.split(",")):
                raise ValueError("unknown discussion participant")
            used.add(arg)
            flags.extend([arg, val])
            i += 2
        else:
            body.append(arg)
            i += 1
    if not body:
        raise ValueError("give the task, message or question")
    if op == "say":
        if "--to" not in used:
            flags.extend(["--to", "all"])
        # say is written directly with board.post, retaining via=ui and the person's identity.
        return ["ccx", "say", *flags, "--", " ".join(body)]
    if op == "run":
        if "--to" in used and flags[flags.index("--to") + 1] == "all":
            raise ValueError("run: one destination")
        if "--mode" not in used:
            mode = "read"
            if "--role" in used:
                from . import roles
                row = roles.get(rd.p, root, flags[flags.index("--role") + 1], load_config(rd.p))
                mode = _role_mode(row, " ".join(body))["mode"]
            flags.extend(["--mode", mode])
    return ["ccx", op, "--from", "user", "--cwd", str(root), *flags,
            *(["--confirmed"] if op == "discuss" else []), "--", " ".join(body)]


def _ui_providers(rd: Reader) -> tuple:
    return tuple((rd.cfg().get("providers") or {}).keys())


def execute_chat(p: Paths, argv: list[str], root: Path) -> dict:
    """Start exactly the confirmed argv in the background; audit events are separate from cost rows.

    CCX_RUN_ID binds the receipt link before launch. `ui_command` ledger events carry via=ui without duplicating
    the CLI's spending entries. The board notice and run record carry the same provenance.
    """
    import subprocess
    from . import ledger
    from .config import ccx_argv
    from .winproc import BACKGROUND
    if len(argv) < 3 or argv[0] != "ccx" or argv[1] not in ("run", "discuss", "show"):
        raise ValueError("not a confirmed dialogue command")
    rid = ledger.new_run_id(p) if argv[1] == "run" else None
    ident = rid or secrets.token_hex(8)
    # The CLI's detached-refusal path needs bg.log to persist a not_delegated record before any agent starts.
    log = p.runs / rid / "bg.log" if rid else p.state / "ui-actions" / f"chat-{ident}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    status_file = p.state / "ui-actions" / f"chat-{ident}.json"
    status_file.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CCX_HUB": str(p.hub), "PYTHONUTF8": "1"}
    env.pop("CCX_RUN_ID", None)
    if rid:
        env["CCX_RUN_ID"] = rid
    did = None
    if argv[1] == "discuss":
        from .discuss import new_id
        did = new_id()
        env["CCX_DISCUSS_ID"] = did
    status = {"action": ident, "command": argv[1], "run_id": rid, "discussion_id": did,
              "log": str(log), "state": "starting", "show_run": argv[2] if argv[1] == "show" else None}
    status_file.write_text(json.dumps(status), encoding="utf-8")
    try:
        with open(log, "wb") as fh:
            proc = subprocess.Popen([*ccx_argv(), *argv[1:]], cwd=str(root), env=env, stdin=subprocess.DEVNULL,
                                    stdout=fh, stderr=subprocess.STDOUT, close_fds=True, **BACKGROUND)
    except OSError as exc:
        ledger.append_event(p, {"type": "ui_command_done", "via": "ui", "ts": time.time(), "run_id": rid,
                                "command": argv[1], "exit": None, "error": str(exc)[:600]})
        return {"ok": False, "error": str(exc)[:600]}
    ledger.append_event(p, {"type": "ui_command", "via": "ui", "ts": time.time(), "run_id": rid,
                            "command": argv[1], "pid": proc.pid, "log": str(log)})

    def finish():
        rc = proc.wait()
        tmp = status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({**status, "state": "finished", "exit": rc}), encoding="utf-8")
        ledger.replace(tmp, status_file)
        ledger.append_event(p, {"type": "ui_command_done", "via": "ui", "ts": time.time(),
                                "run_id": rid, "command": argv[1], "exit": rc, "log": str(log)})
    threading.Thread(target=finish, daemon=True).start()
    return {"ok": True, "started": True, "pending": True, "pid": proc.pid, "run_id": rid, "log": str(log),
            "href": None, "action": ident, "result_url": f"/api/chat/result/{ident}"}


def chat_result(rd: Reader, ident: str) -> dict:
    """A started command is not a delegated run until its record exists. Expose routing refusals as advice."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ident or ""):
        raise ValueError("bad action id")
    status = rd.json_file(rd.p.state / "ui-actions" / f"chat-{ident}.json")
    if not isinstance(status, dict):
        raise FileNotFoundError("no UI command")
    done = status.get("state") == "finished"
    out = {"ok": status.get("exit", 0) == 0, "pending": not done, "action": ident,
           "result_url": f"/api/chat/result/{ident}", "href": None}
    rid = status.get("run_id")
    def decision(route):
        return ((route.get("policy") or {}).get("mode") or (route.get("choice") or {}).get("recommend")
                or ("self" if route.get("tier") == "T0" else "not_delegated"))
    if rid:
        f = rd.p.runs / rid / "run.json"
        rec = rd.json_file(f)
        if isinstance(rec, dict):
            if rec.get("kind") in ("not_delegated", "refused"):
                route = rec.get("route") or {}
                return {**out, "pending": False, "delegated": False, "route": route,
                        "decision": decision(route),
                        "reason": rec.get("error") or route.get("advice") or (rec.get("result") or {}).get("summary")}
            out["href"] = f"/runs/{rid}"
        elif done and isinstance(_no_record(f), RunUnreadable):
            out.update(ok=False, error=ledger.cannot_read(rid), href=f"/runs/{rid}")
        elif done:
            # Foreground CLI output is also understood for older/refusing entry points without a record.
            text = _run_text(rd.p.runs / rid, "bg.log")["text"]
            try:
                result = json.loads(text)
            except (ValueError, RecursionError):
                result = {}
            if isinstance(result, dict) and result.get("delegated") is False:
                route = result.get("route") or {}
                out.update(delegated=False, route=route, decision=decision(route),
                           reason=result.get("advice") or route.get("advice"))
            else:
                out.update(ok=False, error=text[-1500:] or "command ended without a run record")
    elif status.get("command") == "show":
        if (rd.p.runs / str(status.get("show_run")) / "run.json").is_file():
            out["href"] = f"/runs/{status['show_run']}"
    elif status.get("discussion_id"):
        out["href"] = f"/#/discuss/{status['discussion_id']}"
    return out


def seed_run_visibility(p: Paths, run_ids: list[str] | None = None) -> None:
    """Enrich the isolated demo's existing records without changing its states or cost samples."""
    rd = Reader(p)
    for rid in run_ids or ("demo-r-ok", "demo-r-review", "demo-r-running"):
        try:
            d, rec = _run_record(rd, rid)
        except FileNotFoundError:
            continue
        ts = float(rec["ts"])
        iso = lambda n: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts + n))
        artifacts = {"brief.md": _visible_brief(d), "shared-context.md": "Demo project: keep the public API stable.\n"}
        if rec.get("to") == "claude":
            ev = [{"timestamp": iso(1), "type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "read-1", "name": "Read", "input": {"file_path": "orders.py"}}]}}]
        else:
            ev = [{"timestamp": iso(1), "type": "item.completed", "item": {"type": "command_execution",
                   "id": "c1", "command": "python -m pytest -q tests/test_orders.py", "exit_code": 0,
                   "aggregated_output": "2 passed"}},
                  {"timestamp": iso(2), "type": "item.completed", "item": {"type": "file_change",
                   "changes": [{"path": "orders.py", "kind": "update"}]}},
                  {"timestamp": iso(3), "type": "item.completed", "item": {"type": "agent_message",
                   "text": "Demo repair round: adjusted the expiry boundary and reran the focused check."}}]
        artifacts["events.visibility.log"] = "".join(json.dumps(e) + "\n" for e in ev)
        for name, text in artifacts.items():
            if not (d / name).exists():
                (d / name).write_text(text, encoding="utf-8")
        root = project_root(rec.get("cwd"))
        if root:
            board.post_run(root, rec, "started")
            if rec.get("state") != "running":
                board.post_run(root, rec, "finished")
        if rid == "demo-r-review":
            # A historical summary inside this fixture keeps its eight-run safety invariant and cost ruler.
            f = d / "repair-rounds.json"
            if not f.exists():
                f.write_text(json.dumps([{"round": 1, "kind": "review_failed", "summary":
                    "Demo repair attempt: added an expiry check and reran the focused fixture; review still found the UTC boundary wrong."}]),
                    encoding="utf-8")


# ------------------------------------------------------------------ the server
def _static(name: str) -> bytes:
    raw = (STATIC / name).read_bytes()
    return _lead_strings(raw) if name == "strings.json" else raw


def _agent_strings() -> bytes:
    """The desktop agent view's table (#1356): the overview's strings plus agent-strings.json, which holds only its
    own af_ keys, so strings.json and everything served from it stay exactly as they are."""
    strings = json.loads(_static("strings.json"))
    for lang, words in json.loads(_static("agent-strings.json")).items():
        strings[lang].update(words)
    return json.dumps(strings, ensure_ascii=False).encode("utf-8")


def _lead_strings(raw: bytes) -> bytes:
    """The page's strings; a tool that can lead and has no "continue with" label of its own gets one made from its
    adapter's label, so its switch-lead button reads like the others (#1199). Unchanged when every one has it."""
    strings = json.loads(raw)
    lacking = [a for a in agents.leads() if f"b_cont_{a}" not in strings["en"]]
    if not lacking:
        return raw
    for lang, said in (("en", "Continue with {}"), ("zh", "交给 {} 继续")):
        for a in lacking:
            strings[lang].setdefault(f"b_cont_{a}", said.format(agents.get(a).display()))
    return json.dumps(strings, ensure_ascii=False).encode("utf-8")


CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
TYPES = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
         "app.css": "text/css; charset=utf-8", "strings.json": "application/json; charset=utf-8",
         "agent.js": "text/javascript; charset=utf-8", "agent.css": "text/css; charset=utf-8"}
# `ccx ui --workbench` (experimental) serves only these files, and the overview never serves them.
WORKBENCH_TYPES = {"workbench.html": "text/html; charset=utf-8", "workbench.js": "text/javascript; charset=utf-8",
                   "workbench.css": "text/css; charset=utf-8", "stream_surface.js": "text/javascript; charset=utf-8"}


class _PersonCheckRefused(Exception):
    def __init__(self, kind: str, why: str, copy: str | None):
        self.body = {"error": "person_check_unavailable", "kind": kind, "why": why}
        if copy:
            self.body["copy"] = copy


class UI:
    """The running server. `serve()` blocks until the page has been gone for IDLE_S (or stop())."""

    def __init__(self, p: Paths, project: Path | None = None, days: float = 7, port: int = 0,
                 idle_s: float = IDLE_S, first_beat_s: float = FIRST_BEAT_S, hidden_idle_s: float = HIDDEN_IDLE_S,
                 *, workbench: bool = False):
        self.p, self.project, self.days = p, project, days
        # The experimental workbench answers its own reads, the page's heartbeat and its own two-step writes (a reply,
        # a verdict: workbench_actions), refuses every other POST and does not post run start/finish notes to project
        # boards (observe_runs).
        self.workbench = workbench
        if workbench:
            from .workbench import Desk
            from .workbench_actions import Clerk
            self.desk = Desk(p, project, days)
            self.clerk = Clerk(p, project, days)
        self.token = secrets.token_urlsafe(24)
        self.idle_s, self.first_beat_s, self.hidden_idle_s = idle_s, first_beat_s, hidden_idle_s
        self.started = time.time()
        self.last_beat: float | None = None
        self.hidden = False                       # the last heartbeat came from a hidden tab
        self.judged: dict[str, tuple] = {}        # run id -> (run record's mtime/size, judge())
        self.reader = Reader(p)
        self.panels = console.Context(p, project, days, config=self.reader.config)
        self.lock = threading.Lock()
        self.settings_lock = threading.RLock()     # check and change the switch together, apart from self.lock
        self.prompts = ui_grants.Prompts()
        self.pending: dict[str, dict] = {}
        self.says: dict[str, dict] = {}            # I1: prepared replies, by nonce
        self.chats: dict[str, dict] = {}           # separate nonce namespace for chat
        self.preparing = {"act": 0, "chat": 0}    # slots reserved by previews still being built
        self.boards: dict[str, tuple[Path, str]] = {}   # U2: project id -> (folder, name) of the boards shown
        self.copy_targets: dict[tuple[str, str | None], tuple[Path, str | None, str | None, str | None]] = {}
        self.why_stopped = ""
        from .tokenflow import Flow
        self.flow = Flow(p)                       # B1: caches of the tokens page (children, parsed lead sessions)
        self.flow_lock = threading.Lock()
        from .demo import is_demo
        self.demo = is_demo(p)                    # U6: a `ccx demo` hub: commands that start an agent are not run
        if self.demo:
            seed_run_visibility(p)
        self.run_seen = {} if workbench else {f.parent.name: "finished" for f in p.runs.glob("*/run.json")
                                              if (self.reader.json_file(f) or {}).get("state") != "running"}
        ui = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ccx-ui"
            sys_version = ""

            def log_message(self, *a):            # quiet: the terminal shows only the URL and the exit
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
                self._drain()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", CSP)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _deny(self, why: str):
                self._send(403, json.dumps({"error": why}).encode())

            def _host_ok(self) -> bool:
                port = self.server.server_address[1]
                return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

            def _token_ok(self) -> bool:
                return hmac.compare_digest(self.headers.get("X-CCX-Token", ""), ui.token)

            def do_GET(self):
                if not self._host_ok():
                    return self._deny("host")
                path = urlsplit(self.path).path
                if ui.workbench:
                    name = {"/": "workbench.html", "/workbench": "workbench.html"}.get(path, path.lstrip("/"))
                    if name in WORKBENCH_TYPES:
                        return self._send(200, _static(name), WORKBENCH_TYPES[name])
                    if not path.startswith("/api/"):
                        return self._send(404, b'{"error":"not found"}')
                if path == "/settings" or (path in ("/", "/index.html") and ui.agent_settings()["enabled"]):
                    return self._send(200, _static("agent.html"), TYPES["index.html"])
                if path == "/agent-strings.json":
                    return self._send(200, _agent_strings(), TYPES["strings.json"])
                name = {"/": "index.html"}.get(path, path.lstrip("/"))
                if re.fullmatch(r"/runs(?:/[A-Za-z0-9_-]{1,64})?/?", path):
                    name = "index.html"
                if name in TYPES:
                    return self._send(200, _static(name), TYPES[name])
                if name in {"panels/shell.js", *(f"panels/{key}.js" for key in console.REGISTRY)}:
                    try:
                        return self._send(200, _static(name), TYPES["app.js"])
                    except FileNotFoundError:
                        return self._send(404, b'{"error":"not found"}')
                if not path.startswith("/api/"):
                    return self._send(404, b'{"error":"not found"}')
                if not self._token_ok():
                    return self._deny("token")
                try:
                    if path == "/api/person-check":
                        status = _person_status()
                        if status.get("available") is True:
                            status = {**status, "reply_copy_only": ui._person_gate(path, "say", probe=True) == "copy"}
                        return self._send(200, json.dumps(status).encode())
                    if ui.workbench:              # its own reads, read-only stream/health, and one run's recorded diff (/api/judge/)
                        if path == "/api/workbench" or re.fullmatch(r"/api/workbench/[0-9a-f]{32}", path):
                            out = ui.desk.snapshot() if path == "/api/workbench" else ui.desk.detail(path.rsplit("/", 1)[1])
                            return self._send(200, json.dumps(out, ensure_ascii=True, allow_nan=False).encode("utf-8"))
                        if re.fullmatch(r"/api/workbench/stream/[A-Za-z0-9_-]{1,64}", path):
                            from . import workbench_stream
                            q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items() if v}
                            rid = path.rsplit("/", 1)[1]
                            raw_after, raw_limit = q.get("after", "0"), q.get("limit", "120")
                            if (len(raw_after) > 18 or len(raw_limit) > 10
                                    or not re.fullmatch(r"[0-9]+", raw_after)
                                    or not re.fullmatch(r"[0-9]+", raw_limit)):
                                return self._send(400, b'{"error":"invalid_query"}')
                            out = workbench_stream.read_stream(
                                ui.p, rid, after=int(raw_after), limit=int(raw_limit),
                            )
                            return self._send(200, json.dumps(out, ensure_ascii=True, allow_nan=False).encode("utf-8"))
                        if re.fullmatch(r"/api/workbench/health/[0-9a-f]{32}", path):
                            from . import workbench_stream
                            pkey = path.rsplit("/", 1)[1]
                            proot = ui.desk.project_root(pkey)
                            out = workbench_stream.project_health(proot, ui.p)
                            return self._send(200, json.dumps(out, ensure_ascii=True, allow_nan=False).encode("utf-8"))
                        if not re.fullmatch(r"/api/judge/[A-Za-z0-9_-]{1,64}", path):   # one run id, nothing else
                            return self._send(404, b'{"error":"not found"}')
                    if path == "/api/agent-friendly":
                        return self._send(200, json.dumps(ui.agent_settings()).encode())
                    if path.startswith("/api/copy-project/"):
                        pid, sep, reply = path.removeprefix("/api/copy-project/").partition("/")
                        if not _PID.fullmatch(pid) or (sep and not re.fullmatch(r"[1-9][0-9]{0,15}", reply)):
                            return self._send(404, b'{"error":"not found"}')
                        return self._send(200, json.dumps(ui.copy_project(pid, reply or None)).encode())
                    if path.startswith("/api/panel/"):
                        panel = path.removeprefix("/api/panel/")
                        if panel not in console.REGISTRY:
                            return self._send(404, b'{"error":"not found"}')
                        out = console.run_panel(panel, ui.panels)
                        return self._send(200, json.dumps(out, allow_nan=False).encode())
                    if path == "/api/data":
                        with ui.lock, display_snapshot(ui.p, ui.reader.config.read(ui.p)[0]):
                            data = collect(ui.p, ui.project, ui.days, ui.reader, quota_wait=False)
                            ui.remember_boards(data)
                        return self._send(200, json.dumps(data, ensure_ascii=False, default=list).encode("utf-8"))
                    if path == "/api/quota":
                        with ui.lock, display_snapshot(ui.p, ui.reader.config.read(ui.p)[0]):
                            out = {"quota": quota_view(ui.reader, wait=False)}
                        return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"))
                    if path == "/api/runs" or path.startswith("/api/runs/"):
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items() if v}
                        with ui.lock:
                            out = (runs_view(ui.reader, q.get("project", ""), q.get("status", ""),
                                             q.get("date", ""), q.get("until", ""), int(q.get("page", "0")),
                                             int(q.get("limit", "200"))) if path == "/api/runs" else
                                   full_run(ui.reader, path[len("/api/runs/"):], int(q.get("after", "0")), q.get("source", "")))
                        return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"))
                    if path.startswith("/api/chat/result/"):
                        with ui.lock:
                            out = chat_result(ui.reader, path[len("/api/chat/result/"):])
                        return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"))
                    if path == "/api/ability":
                        from .ability import table
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items() if v}
                        if q.get("role") or q.get("by_role") == "1":
                            from .roles import ability_table
                            data = ability_table(ui.p, role=q.get("role"), vendor=q.get("vendor"), task=q.get("task"))
                        else:
                            data = table(ui.p, vendor=q.get("vendor"), task=q.get("task"), persist=False)
                        return self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"))
                    if path == "/api/roles":
                        from .roles import table
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items() if v}
                        root = ui.chat_root(q.get("project", ""))
                        data = table(ui.p, root)
                        return self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"))
                    if path.startswith("/api/run/"):
                        return self._send(200, json.dumps(run_detail(ui.p, path[len("/api/run/"):]),
                                                          ensure_ascii=False).encode("utf-8"))
                    if path.startswith("/api/judge/"):        # U1: read-only, one run's own records
                        return self._send(200, json.dumps(ui.judge(path[len("/api/judge/"):]),
                                                          ensure_ascii=False).encode("utf-8"))
                    if path.startswith("/api/conv/"):         # U2: read-only, one project's board
                        return self._send(200, json.dumps(ui.conversation(path[len("/api/conv/"):]),
                                                          ensure_ascii=False).encode("utf-8"))
                    if path in ("/api/tokens", "/api/leadcost"):  # B1: read-only, capped
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items() if v}
                        out = (ui.token_flow(q.get("period", "7d"), q.get("project"), q.get("tests") == "1")
                               if path == "/api/tokens" else ui.lead_cost(q.get("agent", ""), q.get("session", "")))
                        return self._send(200, json.dumps(out, ensure_ascii=False, default=list).encode("utf-8"))
                except (FileNotFoundError, ValueError) as e:
                    if isinstance(e, OSError) and e.filename is not None:   # the system's own: its text is a local path
                        _log_failure(path)
                        return self._send(404, b'{"error":"not found"}')
                    return self._send(404, json.dumps({"error": str(e)[:200]}).encode())
                except Exception:  # noqa: BLE001 — an odd record answers 500, the server keeps going
                    _log_failure(path)
                    return self._send(500, b'{"error":"the local server could not handle this request: '
                                           b'see the output of ccx ui"}')
                return self._send(404, b'{"error":"not found"}')

            def do_POST(self):
                if not self._host_ok():
                    return self._deny("host")
                if not self._token_ok():
                    return self._deny("token")
                try:
                    return self._post()
                except _PersonCheckRefused as e:
                    return self._send(403, json.dumps(e.body).encode())

            def _post(self):
                if urlsplit(self.path).path == "/api/alive":
                    ui.beat(hidden=urlsplit(self.path).query == "hidden=1")
                    return self._send(200, b'{"ok":true}')
                if ui.workbench:                  # its own writes only; the overview's buttons are not here
                    if urlsplit(self.path).path == "/api/workbench/seen":
                        return self._seen()
                    step = {"/api/workbench/prepare": "prepare", "/api/workbench/confirm": "confirm"}.get(
                        urlsplit(self.path).path)
                    return self._desk(step) if step else self._send(403, b'{"error":"not_on_workbench"}')
                if urlsplit(self.path).path == "/api/agent-friendly":
                    return self._agent_setting()
                if urlsplit(self.path).path == "/api/suggestion":
                    return self._suggestion()
                if urlsplit(self.path).path in ("/api/act/prepare", "/api/act/run"):
                    return self._act(urlsplit(self.path).path.rsplit("/", 1)[1])
                if urlsplit(self.path).path in ("/api/say/prepare", "/api/say/run"):
                    return self._act(urlsplit(self.path).path.rsplit("/", 1)[1], say=True)
                if urlsplit(self.path).path in ("/api/chat/prepare", "/api/chat/run"):
                    return self._act(urlsplit(self.path).path.rsplit("/", 1)[1], chat=True)
                return self._send(404, b'{"error":"not found"}')

            def _drain(self):
                """Read a POST body nobody read before answering: closing with unread data makes Windows reset the
                connection, and the client sees ConnectionAbortedError instead of our 403 (a flaky CI test)."""
                if self.command != "POST" or getattr(self, "_drained", False):
                    return
                self._drained = True
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= 65536:
                    self.rfile.read(n)

            def _body(self, limit: int = 4000):
                n = int(self.headers.get("Content-Length") or 0)
                self._drained = 0 < n <= limit
                body = json.loads(self.rfile.read(n).decode("utf-8")) if 0 < n <= limit else None
                if not isinstance(body, dict):
                    raise ValueError("a JSON object")
                return body

            def _act(self, step: str, say: bool = False, chat: bool = False):
                """K6, a button that runs a ccx command, in two requests. prepare {project, task, piece|null, btn,
                fill}: the server finds that button in what it shows now, fills and checks the form values and
                answers the exact command with a one-time nonce. run {nonce}: the page's second click (the person
                read the command) runs it once. The page never sends a command, only which button.
                say (I1): the person's reply to a board thread, the same two steps: prepare {project, thread,
                reply_to|null, text} answers what will be written, run {nonce} writes it once (never runs it)."""
                if not self._same_origin():
                    return self._deny("origin")
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    return self._send(415, b'{"error":"json only"}')
                # Display capability only. A run still requires the nonce and a fresh person check.
                preview = parse_qs(urlsplit(self.path).query).get("grant_preview") == ["1"]
                if say:
                    ui._person_gate(urlsplit(self.path).path, "say")
                try:
                    body = self._body(SAY_BODY_MAX if say or chat else 4000)
                    if chat and step == "run":
                        nonce = str(body.get("nonce") or "")
                        out = ui.run_chat(nonce, ui._chat_gate(nonce))
                    elif chat:
                        out = ui.prepare_chat(body, preview=preview)
                    elif say:
                        out = ui.prepare_say(body) if step == "prepare" else ui.run_say(str(body.get("nonce") or ""))
                    elif step == "prepare":
                        out = ui.prepare(body, preview=preview)
                    else:
                        out = ui.run_prepared(str(body.get("nonce") or ""))
                except grants.Refused as e:
                    if chat and step == "run" and e.code == "changed":
                        return self._send(200, b'{"ok":false,"reason":"changed","grant_state":"refused"}')
                    if e.code == "outcome_unknown":
                        return self._send(200, b'{"ok":false,"reason":"outcome_unknown"}')
                    return self._send(403, json.dumps({"error": e.code}).encode())
                except (LookupError, FileNotFoundError) as e:
                    return self._send(409, json.dumps({"error": str(e)[:300]}).encode())
                except (ValueError, TypeError, KeyError) as e:
                    return self._send(400, json.dumps({"error": str(e)[:300]}).encode())
                try:
                    response = json.dumps(out, ensure_ascii=False).encode("utf-8")
                except Exception:
                    if step != "run" or "grant_state" not in out:
                        raise
                    _log_failure("encoding grant receipt")
                    response = b'{"ok":false,"reason":"outcome_unknown"}'
                return self._send(200, response)

            def _desk(self, step: str):
                """The workbench's reply / verdict, two requests: prepare {key, revision, action, text, reason}
                answers what would be written with a one-time nonce; confirm {nonce} writes it once. The same checks
                as the overview's buttons (Host, token, Origin, JSON only, a size cap) come first."""
                from .workbench_actions import Invalid, Refused, Unconfirmed
                if not self._same_origin():
                    return self._deny("origin")
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    return self._send(415, b'{"error":"json only"}')
                try:
                    body = self._body(SAY_BODY_MAX)
                except (ValueError, TypeError):
                    ui._person_gate(urlsplit(self.path).path, "accept")
                    return self._send(400, b'{"error":"bad_request"}')
                ui._person_gate(urlsplit(self.path).path, "say" if body.get("action") == "reply" else "accept")
                try:
                    out = ui.clerk.prepare(body) if step == "prepare" else ui.clerk.confirm(body)
                    code = 200
                except Refused as e:
                    code, out = 409, {"error": e.code, **e.info}
                except Invalid as e:
                    code, out = 400, {"error": e.code, **e.info}
                except Unconfirmed as e:          # a write may have happened: the page says to look, never retries
                    code, out = 500, {"error": e.code, "detail": e.detail[:200], **e.info}
                except Exception as e:  # noqa: BLE001 — prepare writes nothing: an odd record answers 500
                    code, out = 500, {"error": "server", "detail": f"{type(e).__name__}"[:200]}
                return self._send(code, json.dumps(out, ensure_ascii=True, allow_nan=False, default=str).encode("utf-8"))

            def _seen(self):
                """#1257: "all seen" {generated}: moves this machine's last-seen position to what that snapshot showed."""
                if not self._same_origin():
                    return self._deny("origin")
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    return self._send(415, b'{"error":"json only"}')
                try:
                    body = self._body(1000)
                    project = body.get("project")
                    if project is not None and not isinstance(project, str):
                        raise ValueError("project")
                    out = {"ok": True, "marked": ui.desk.mark_seen(body.get("generated"), project)}
                    return self._send(200, json.dumps(out).encode())
                except (ValueError, TypeError):
                    return self._send(400, b'{"error":"bad_request"}')
                except LookupError:
                    return self._send(409, b'{"error":"changed"}')
                except OSError:
                    return self._send(500, b'{"error":"seen_write"}')
                except Exception:  # noqa: BLE001 — an odd record answers 500, the server keeps going
                    return self._send(500, b'{"error":"server"}')

            def _same_origin(self) -> bool:
                """Writes (a note's yes / no, a button's command) only from this page. A browser always sends Origin on a POST; it must be this
                server's own, and Sec-Fetch-Site (when sent) same-origin. Host and token are checked before."""
                port = self.server.server_address[1]
                if self.headers.get("Origin", "") not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                    return False
                return self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"

            def _agent_setting(self):
                """One boolean only, using the same settings writer as ccx config set."""
                from .config import set_setting
                if not self._same_origin():
                    return self._deny("origin")
                if self.headers.get_content_type() != "application/json":
                    return self._send(415, b'{"error":"json only"}')
                try:
                    body = self._body(128)
                    if set(body) != {"enabled"} or not isinstance(body["enabled"], bool):
                        return self._send(400, b'{"error":"bad_request"}')
                    with ui.settings_lock:
                        if ui._read_agent_mode():
                            if body["enabled"]:
                                return self._send(200, json.dumps(body).encode())
                            return self._send(403, b'{"error":"off_from_terminal",'
                                                   b'"copy":"ccx config set ui.agent_friendly off"}')
                        set_setting(ui.p, "ui.agent_friendly", "on" if body["enabled"] else "off")
                    return self._send(200, json.dumps(body).encode())
                except (OSError, ValueError, TypeError):
                    return self._send(400, b'{"error":"af_save_error"}')

            def _suggestion(self):
                """The person's yes or no on a suggested note (H5): {"id": N, "accept": true|false}."""
                if not self._same_origin():
                    return self._deny("origin")
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    return self._send(415, b'{"error":"json only"}')
                try:
                    body = self._body(1000)
                    if body.get("accept") is True:
                        note = body.get("id")
                        copy = f"ccx mem accept {note}" if type(note) is int and note > 0 else None
                        ui._person_gate("/api/suggestion", "memory", copy=copy)
                    sid, accept = int(body["id"]), body["accept"]
                    if not isinstance(accept, bool):
                        raise ValueError("accept: true or false")
                except (ValueError, TypeError, KeyError):
                    return self._send(400, b'{"error":"want {\\"id\\": N, \\"accept\\": true|false}"}')
                from . import memsuggest
                try:
                    with ui.lock:
                        out = memsuggest.decide(ui.p, sid, accept)
                except ValueError as e:
                    return self._send(409, json.dumps({"error": str(e)[:200]}).encode())
                return self._send(200, json.dumps(out, ensure_ascii=False).encode("utf-8"))

            do_HEAD = do_GET

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]

    def find_button(self, want: dict) -> dict:
        """The button `want` names ({project, task, piece|null, btn: "a<i>" act / "c<i>" control}) in the data the
        page is shown now; LookupError when it is gone (the run moved on) or never offered a command to run."""
        with self.lock:
            data = collect(self.p, self.project, self.days, self.reader, quota_wait=False)
        pr = next((x for x in data["projects"] if x["id"] == want.get("project")), None)
        if want.get("task") == "_lead":              # U7: the project's switch-lead panel (its buttons are c<i>)
            tk = (pr or {}).get("lead_switch")
            want = {**want, "piece": None}
        else:
            tk = next((x for x in (pr or {}).get("tasks") or [] if x["id"] == want.get("task")), None)
        if tk is None:
            raise LookupError("that task is no longer on the page: reload")
        holder = tk
        if want.get("piece") is not None:
            holder = next((x for x in _walk(tk["pieces"]) if x["id"] == want.get("piece")), None)
            if holder is None:
                raise LookupError("that piece is no longer on the page: reload")
        m = re.fullmatch(r"([ac])(\d{1,2})", str(want.get("btn") or ""))
        if not m:
            raise ValueError("btn: a<i> or c<i>")
        group = ((holder.get("act") or {}).get("buttons") if m.group(1) == "a" else holder.get("ctl")) or []
        i = int(m.group(2))
        if i >= len(group) or not group[i].get("run"):
            raise LookupError("that button is no longer there, or only shows a command: reload")
        return group[i]

    def _read_agent_mode(self) -> bool:
        """Fresh read for writes. Only navigation may treat a read error as off."""
        with self.settings_lock:
            section = load_config(self.p).get("ui", {})
        enabled = section.get("agent_friendly", False) if isinstance(section, dict) else None
        if not isinstance(enabled, bool):
            raise ValueError("ui.agent_friendly must be true or false")
        return enabled

    def _person_gate(self, route: str, kind: str | None, *, copy: str | None = None,
                     argv: list[str] | None = None, given: dict | None = None,
                     allow_grant=False, probe=False, job=None) -> bool | str:
        """Return the mode for ordinary actions, 'verify' only on routes backed by a grant consumer."""
        try:
            enabled = self._read_agent_mode()
        except (OSError, ValueError, TypeError, AttributeError):
            enabled = True
        if not enabled or kind is None:
            return enabled
        if probe:
            return "copy"
        status = _person_status()
        if allow_grant and status.get("available") is True:
            return "verify"
        why = "copy_only" if status.get("available") is True else status.get("why") or "unavailable"
        self._refuse_person(route, kind, why, copy, argv, given, job=job)

    def _refuse_person(self, route, kind, why, copy=None, argv=None, given=None, *, job=None):
        try:
            ledger.append_event(self.p, {"type": "person_check_refused", "route": route, "kind": kind,
                                         "why": why, "ts": time.time()})
        except Exception:  # A failed audit write must never let the operation through.
            _log_failure(route)
        if job is not None:
            copy = self._prepared_copy(job, chat=route == "/api/chat/run")
        elif argv is not None:
            try:
                args = fill(argv, given) if given is not None else argv
                copy = _manual_command(args)
            except (AttributeError, ValueError, TypeError, OverflowError):
                pass  # Invalid form values cannot yield a command. Still refuse the request.
        raise _PersonCheckRefused(kind, why, copy)

    def _chat_copy(self, root: Path, argv: list[str], folder_id: tuple[int, int] | None) -> str | None:
        """Render a validated chat command. Terminal discussions and messages carry no UI approval."""
        op = argv[1]
        if not argv[-1].strip() or folder_id is None or _chat_folder(root) != folder_id:
            return None
        if op in ("run", "say") and argv[-1] == "-":
            return None  # A lone dash reads stdin instead of the previewed task or message.
        if op in ("say", "discuss"):
            if op == "say":
                # An empty thread would silently start a new one.
                if "--thread" in argv[2:-2] and not argv[argv.index("--thread") + 1].strip():
                    return None
                argv = [*argv[:2], "--cwd", str(root), *argv[2:]]
            else:
                # Keep the selected project, options and literal question, dropping the UI-only flags.
                options = argv[argv.index("--cwd"):-2]
                options.remove("--confirmed")
                if "--with" in options:
                    from . import discuss
                    names = options[options.index("--with") + 1].split(",")
                    try:
                        if discuss.participants(self.reader.cfg(), names) != names:
                            return None
                    except (OSError, ValueError, TypeError, LookupError):
                        return None  # Even a previously prepared discussion may no longer be valid.
                argv = [*argv[:2], *options, *argv[-2:]]
        return _manual_command(argv)

    def _undo_current(self, job):
        if "undo_hash" not in job:
            undo_preview(self.p, job["argv"][2])  # keep the ordinary button's validation and errors
            return True
        try:
            current = undo_preview(self.p, job["argv"][2], full=True)
            return grants.content_hash({}, current) == job["undo_hash"]
        except Exception as exc:
            raise LookupError("preview unavailable: preview again") from exc

    def _prepared_copy(self, job, *, chat):
        """Validate the original preview at the point of fallback, including after verifier setup."""
        argv = job["argv"]
        if chat:
            if job.get("source_op") not in CHAT_COPY_COMMANDS:  # review expands to run with a generated file
                return None
            if not self._same_chat_folder(job):
                return None
            self._check_chat_role(job)
        # A button prepared outside protected mode has no bound queue, run or worktree snapshot.
        if not chat and not job.get("gid"):
            if argv[1] == "verify":
                return None  # Preserve the original refusal for an old verdict, without a command.
            raise LookupError("preview unavailable: preview again")
        if argv[1] == "undo" and "undo_hash" not in job:
            raise LookupError("preview unavailable: preview again")
        try:
            current = argv[1] != "undo" or self._undo_current(job)
            if not chat:
                current = current and self._same_work_folders(job)
            if current and job.get("gid"):
                current = ui_grants.preview_current(self.p, job["gid"], argv, job["grant_hash"])
        except Exception as exc:
            raise LookupError("preview unavailable: preview again") from exc
        if not current:
            raise LookupError("content changed: preview again")
        copy = self._chat_copy(job["root"], argv, job["folder_id"]) if chat else _manual_command(argv)
        # A recheck or verifier startup can outlast a saved preview.
        if "until" in job and job["until"] <= time.time():
            if chat:
                return None
            raise LookupError("this confirmation has expired or was used: preview again")
        return copy

    def _chat_gate(self, nonce):
        try:
            return self._person_gate("/api/chat/run", "spend", allow_grant=True)
        except _PersonCheckRefused as exc:
            with self.lock:
                job = self.chats.pop(nonce, None)
            if job and job["until"] > time.time():
                copy = self._prepared_copy(job, chat=True)
                if copy:
                    exc.body["copy"] = copy
            raise

    def _draft(self, job, ttl):
        from .grant_dispatch import BatchNotReady
        argv = job["argv"]
        try:
            return ui_grants.draft(self.p, argv, ttl, undo_hash=job.get("undo_hash"))
        except BatchNotReady as exc:
            # An ineligible queue has explicit guidance, before a draft is made.
            self._refuse_person("/api/act/prepare", person_kind(argv), str(exc), argv=argv)
        except grants.Refused as exc:
            if exc.code == "changed":
                raise LookupError("content changed: preview again") from exc
            raise LookupError("preview unavailable: preview again") from exc
        except Exception as exc:
            # A failed draft may be incomplete. Never expose storage details or an unchecked command.
            raise LookupError("preview unavailable: preview again") from exc

    def _drop_expired(self, now):
        """Also from the watcher: a preview nobody confirmed keeps its folders open, so a disk could not be ejected."""
        for jobs in (self.pending, self.chats):
            for key in [k for k, v in jobs.items() if v["until"] <= now]:
                del jobs[key]

    def _save_preview(self, kind, job, verify):
        """Reserve capacity before drafting. Neither git nor ledger I/O holds the dashboard lock."""
        jobs = self.chats if kind == "chat" else self.pending
        ttl = CHAT_TTL_S if kind == "chat" and not verify else ACT_TTL_S
        with self.lock:
            now = time.time()
            self._drop_expired(now)
            if len(jobs) + self.preparing[kind] >= 20:
                raise LookupError("too many unconfirmed commands" if kind == "chat"
                                  else "too many unconfirmed actions: wait a minute")
            self.preparing[kind] += 1
        nonce = None
        try:
            grant, details = self._draft(job, ttl) if verify else ({}, {})
            job.update(gid=grant["id"] if verify else None, until=details.get("expires", time.time() + ttl))
            if verify:
                job["grant_hash"] = grant["hash"]
            nonce = secrets.token_urlsafe(18)
        finally:
            with self.lock:
                self.preparing[kind] -= 1
                if nonce is not None:
                    jobs[nonce] = job
        return {"nonce": nonce, "ttl_s": ttl, **details}

    @contextmanager
    def _confirmed(self, job, gate, route):
        """A nonce from before a mode change cannot authorize a new kind of action."""
        gid = job.get("gid")
        if not gid:
            yield job["argv"]
            return
        if gate != "verify":
            raise LookupError("mode changed: preview again")
        try:
            if "folder_id" in job:
                def chat_current():
                    if not self._same_chat_folder(job):
                        return False
                    role = job.get("role_preview")
                    return not role or self.role_preview(job["root"], job["argv"]) == role

                self.prompts.approve(self.p, gid, expected_hash=job["grant_hash"], still_current=chat_current)
            elif job["folders"]:
                self.prompts.approve(self.p, gid, expected_hash=job["grant_hash"],
                                     still_current=lambda: self._same_work_folders(job))
            else:
                self.prompts.approve(self.p, gid, expected_hash=job["grant_hash"])
        except grants.Refused as exc:
            if exc.code == "person_check_unavailable":
                kind = "spend" if route == "/api/chat/run" else person_kind(job["argv"])
                self._refuse_person(route, kind, "unavailable", job=job)
            raise
        except Exception as exc:
            raise grants.Refused("verification_error") from exc
        try:
            yield ui_grants.with_grant(job["argv"], gid)
        except Exception as exc:
            # The child may already have acted, even if all we lost was the audit write.
            _log_failure("after person check")
            raise grants.Refused("outcome_unknown") from exc

    def prepare(self, want: dict, *, preview=False) -> dict:
        b = self.find_button(want)
        enabled = self._person_gate("/api/act/prepare", b["person"], argv=b["argv"], given=want.get("fill") or {},
                                    allow_grant=preview)
        argv = fill(b["argv"], want.get("fill"))
        if enabled == "verify" and b["label"] in ("b_resume", "b_more_budget"):
            argv.insert(3, "Continue the original task.")
        if enabled and _button_key(argv) == ("q", "budget"):
            argv.append("--lower-only")
        extra = {}
        if b.get("handoff"):                          # U7: from the current lead's session file when there is one
            argv, extra["transcript"] = handoff_argv(self.p, argv, b["handoff"]["by"])
        if argv[1:2] == ["undo"]:                     # the dry run's lists in the confirm box; refused when unsafe
            extra["undo"] = undo_preview(self.p, argv[2], full=enabled == "verify")
        if argv[1:3] == ["q", "accept"]:              # a refusal (protected branch, ...) said now, not in a log
            merge_preview(self.p, argv)
        cmd = _action_preview(argv)
        if self.demo and b["spends"]:                 # U6: a demo hub never starts an agent; the command is shown
            return {"nonce": None, "cmd": cmd, "spends": True, "demo": True, "ttl_s": 0}
        job = {"argv": argv, "spends": b["spends"], "bg": bool(b.get("bg")), **self._bind_folders(argv)}
        if enabled == "verify" and "undo" in extra:
            job["undo_hash"] = grants.content_hash({}, extra["undo"])
        details = self._save_preview("act", job, enabled == "verify")
        if "undo_hash" in job:
            plan = details["target"]["preview"]
            extra["undo"] = {key: plan.get(key) for key in ("restore", "move_aside", "unstage", "chain_from")}
        return {"cmd": cmd, "spends": b["spends"], **extra, **details}

    def run_prepared(self, nonce: str) -> dict:
        with self.lock:
            job = self.pending.pop(nonce, None)       # once: a second run of the same nonce finds nothing
        if not job or job["until"] < time.time():
            raise LookupError("this confirmation has expired or was used: press the button again")
        argv = job["argv"]
        enabled = self._person_gate("/api/act/run", person_kind(argv), job=job, allow_grant=bool(job.get("gid")))
        if enabled and _button_key(argv) == ("q", "budget") and "--lower-only" not in argv:
            argv.append("--lower-only")  # prepared before desktop agent mode was enabled
        if self.demo and job["spends"]:
            raise LookupError("demo data: a command that starts an agent is shown, not run")
        if argv[1] == "undo" and not self._undo_current(job):  # a resume may have started since preparation
            raise LookupError("undo plan changed: preview again")
        if not self._same_work_folders(job):
            raise LookupError("content changed: preview again")
        with self._confirmed(job, enabled, "/api/act/run") as command:
            out = execute(self.p, command, background=job["spends"] or bool(job.get("bg")))
            if job.get("gid"):
                out = ui_grants.result(self.p, job["gid"], out)
            if job["argv"][1:2] == ["handoff"] and out.get("ok"):
                out["handoff"] = handoff_result(job["argv"], out.get("out") or "")
            return {**out, "cmd": _action_preview(job["argv"])}

    # ---------------------------------------------------------------- U2 / I1: the conversation and the reply
    def chat_root(self, pid: str) -> Path:
        """Select a server-known project, including one that has no board yet."""
        if pid and not _PID.fullmatch(pid):
            raise ValueError("bad project id")
        roots = { _pid(r): r for r in _catalog(self.reader) }
        for f in self.p.runs.glob("*/run.json"):
            rec = self.reader.json_file(f)
            root = project_root(rec.get("cwd")) if isinstance(rec, dict) else None
            if root:
                roots[_pid(root)] = root
        # the page names a repository for its linked worktrees (#1174): picking it runs commands in the repository
        for root in list(roots.values()):
            top = shown_project(root)
            roots.setdefault(_pid(top), top)
        if self.project:                              # --project: its own folder, also under the repository's id
            root = project_root(str(self.project)) or self.project
            roots[_pid(root)] = roots[_pid(shown_project(root))] = root
        tops = {_pid(shown_project(root)) for root in roots.values()}
        if not pid and len(tops) == 1:
            return roots[tops.pop()]
        if pid not in roots:
            raise ValueError("select a project shown on the page")
        return roots[pid]

    def prepare_chat(self, want: dict, *, preview=False) -> dict:
        try:
            gate = self._person_gate("/api/chat/prepare", "spend", allow_grant=preview)
            words = None if "task" in want else _chat_words(want.get("text"))
            source_op = "run" if words is None else words[0]
            if gate == "verify" and source_op != "run":
                self._refuse_person("/api/chat/prepare", "spend", "copy_only")
        except _PersonCheckRefused as exc:
            try:
                root = self.chat_root(str(want.get("project") or ""))
                folder_id = _chat_folder(root)
                argv = (role_chat_argv(want, root, self.reader) if "task" in want else
                        chat_argv(want.get("text"), root, self.reader, copy_only=True))
                copy = self._chat_copy(root, argv, folder_id)
                if copy:
                    exc.body["copy"] = copy
            except (OSError, ValueError, LookupError, TypeError):
                pass
            raise
        root = self.chat_root(str(want.get("project") or ""))
        held = _Held(root)
        folder_id = _chat_folder(root)
        if folder_id is None:
            raise ValueError("the selected project no longer exists")
        with self.lock:
            argv = (role_chat_argv(want, root, self.reader) if words is None else
                    _chat_words_argv(words, root, self.reader))
            role_preview = self.role_preview(root, argv)
        verify = gate == "verify" and not self.demo
        if verify and (argv[1] != "run" or argv[-1] == "-" or not argv[-1].strip()):
            self._refuse_person("/api/chat/prepare", "spend", "copy_only")
        job = {"argv": argv, "root": root, "source_op": source_op, "folder_id": folder_id, "held": held,
               **({"role_preview": role_preview} if role_preview else {})}
        details = self._save_preview("chat", job, verify)
        hint = role_preview["mode_hint"] if role_preview else None
        # one entry stands for the repository and its worktrees: say which of them a command goes to (#1174)
        where = Path(argv[5]) if argv[4:5] == ["--cwd"] else root
        main = argv[1] != "show" and where == root and _has_linked_worktrees(root)
        if hint and want.get("mode"):
            hint = {**hint, "source": "explicit", "why": "--mode given", "evidence": ""}
        return {"argv": argv, "cmd": "ccx " + " ".join(_preview_argument(x) for x in argv[1:]),
                "estimate": "unknown" if argv[1] in ("run", "discuss") else 0,
                **({"role": role_preview["role"], "brief": role_preview["brief"]} if role_preview else {}),
                **({"mode_hint": hint} if hint else {}), **({"main_repo": root.name} if main else {}),
                "demo": self.demo, "spends": argv[1] in ("run", "discuss"), **details}

    def role_preview(self, root: Path, argv: list[str]) -> dict | None:
        if argv[1] != "run" or "--role" not in argv:
            return None
        from . import roles
        # Read afresh at both clicks: a changed model, check, permission or template invalidates confirmation.
        cfg = load_config(self.p)
        name = argv[argv.index("--role") + 1]
        role = roles.get(self.p, root, name, cfg)
        text = roles.brief(self.p, root, name, argv[-1], cfg)
        if len(text) > SAY_MAX:
            raise ValueError(f"role template and task exceed {SAY_MAX} characters; shorten the template or use CLI")
        hint = _role_mode(role, argv[-1])
        selected = argv[argv.index("--mode") + 1]
        if selected != hint["mode"]:
            hint = {"mode": selected, "source": "explicit", "why": "--mode given", "evidence": ""}
        return {"role": role, "brief": text, "mode_hint": hint, "configuration": roles.table(self.p, root, cfg)}

    def _bind_folders(self, argv):
        """What a preview keeps about the folders its agent would work in."""
        try:
            paths = _work_folders(self.p, argv)
            held = _Held(*paths)                      # before the look, so that the number seen stays taken
            folders = {path: _folder_state(path) for path in paths}
        except (OSError, ValueError, LookupError, RuntimeError) as exc:
            raise LookupError("preview unavailable: preview again") from exc   # no storage details on the page
        if paths and folders[paths[0]][1] is None:
            raise LookupError("the folder this task works in is not there")
        return {"folders": folders, "held": held}

    @staticmethod
    def _same_work_folders(job):
        try:
            return all(_folder_state(path) == state for path, state in job["folders"].items())
        except (OSError, ValueError, RuntimeError):
            return False                              # a folder that cannot be looked at is not the previewed one

    @staticmethod
    def _same_chat_folder(job):
        return job.get("folder_id") is not None and _chat_folder(job["root"]) == job["folder_id"]

    def _check_chat_role(self, job):
        if job.get("role_preview"):
            try:
                current = self.role_preview(job["root"], job["argv"]) == job["role_preview"]
            except Exception:
                current = False  # An unreadable role invalidates the preview before a prompt or copy.
            if not current:
                raise LookupError("role configuration or template changed: preview again")

    def run_chat(self, nonce: str, gate) -> dict:
        from . import ledger
        with self.lock:
            job = self.chats.pop(nonce, None)
        if not job or job["until"] < time.time():
            raise LookupError("this confirmation has expired or was used: preview again")
        argv, root = job["argv"], job["root"]
        if gate == "verify" and not job.get("gid"):
            self._refuse_person("/api/chat/run", "spend", "copy_only", job=job)
        if not self._same_chat_folder(job):
            raise LookupError("content changed: preview again")
        self._check_chat_role(job)
        op = argv[1]
        if self.demo and op in ("run", "discuss"):
            return {"ok": True, "demo": True, "executed": False, "href": "/runs/demo-r-ok"}
        if op == "say":
            to = argv[argv.index("--to") + 1]
            thread = argv[argv.index("--thread") + 1] if "--thread" in argv else None
            e = board.post(root, "user", to, argv[-1], thread=thread, via="ui",
                           max_machine=_max_machine(self.reader.cfg()))
            ledger.append_event(self.p, {"type": "ui_command", "via": "ui", "ts": time.time(), "command": "say",
                                         "board_id": e["id"], "cwd": str(root)})
            return {"ok": True, "posted": e["id"], "href": f"/#/conv/{_pid(root)}"}
        with self._confirmed(job, gate, "/api/chat/run") as command:
            out = execute_chat(self.p, command, root)
            if job.get("gid"):
                out = ui_grants.result(self.p, job["gid"], out)
            if not out.get("ok"):
                return out
            board.post(root, "user", "all", f"UI {op}: {argv[-1]}", thread=f"ui:{out.get('action') or nonce}", via="ui")
            if out.get("run_id"):
                rec = {"run_id": out["run_id"], "caller": "user", "to": argv[argv.index("--to") + 1] if "--to" in argv else "auto",
                       "label": argv[-1], "via": "ui"}
                board.post_run(root, rec, "started", via="ui")
            return out

    def observe_runs(self) -> None:
        """While UI is open, append lifecycle transitions outside the read-only HTTP handlers."""
        from . import ledger
        ui_runs = {r.get("run_id") for r in ledger.rows(self.p) if r.get("type") == "ui_command" and r.get("via") == "ui"}
        for f in self.p.runs.glob("*/run.json"):
            with self.lock:
                rec = self.reader.json_file(f)
            if not isinstance(rec, dict) or not rec.get("run_id"):
                continue
            rid, state = rec["run_id"], rec.get("state")
            if self.run_seen.get(rid) == state:
                continue
            root = project_root(rec.get("cwd"))
            if root and root.is_dir():
                via = "ui" if rid in ui_runs else "ccx"
                rec = {**rec, "label": rec.get("label") or _short(_visible_brief(f.parent))}
                board.post_run(root, rec, "started", via=via)
                if state != "running":
                    board.post_run(root, rec, "finished", via=via)
            self.run_seen[rid] = state

    def _copy_version(self, root: Path, cwd: Path) -> str | None:
        """Keep the displayed project and the actual checkout tied to the same directories."""
        project_id = _chat_folder(root)
        checkout_id = project_id if cwd == root else _chat_folder(cwd)
        if not project_id or not checkout_id or not project_id[1] or not checkout_id[1]:
            return None
        return self.reader.draft_version({"project": (str(root), project_id), "cwd": (str(cwd), checkout_id)})

    def remember_boards(self, data: dict) -> None:
        self.boards = {c["id"]: (Path(c["path"]), c["name"]) for c in data.get("conversations") or []}
        # The task picker groups worktrees. Reply IDs belong to one particular board, never to the group.
        targets = {}
        for project in data.get("projects") or []:
            root = Path(project["path"])
            project["copy_version"] = self._copy_version(root, self.project or root)
            targets[project["id"], None] = (root, None, None, project["copy_version"])
        for c in data.get("conversations") or []:
            root = self.boards[c["id"]][0]
            c["copy_version"] = self._copy_version(root, root)
            for msg in c["todos"]:
                targets[c["id"], str(msg["id"])] = (root, msg["key"], msg.get("reply_version"), c["copy_version"])
        self.copy_targets = targets

    def copy_project(self, pid: str, reply: str | None) -> dict:
        """Read-only check of a displayed target. No client path, draft, preview or person check."""
        target = self.copy_targets.get((pid, reply))
        if target is None:
            return {}
        root, thread, version, folder = target
        # --project pins the actual checkout for new tasks. Looking up a missing checkout's
        # nearest project root could otherwise silently substitute its parent repository.
        cwd = self.project if self.project and reply is None else root
        try:
            if not folder or self._copy_version(root, cwd) != folder:
                return {}
            out = {"id": pid, "path": str(root), "copy_version": folder}
            if reply is not None:
                # Without a local context, ccx reply in a linked worktree can resolve to its main board.
                if not (root / ".ccx" / "context.md").is_file() and shown_root(str(root)) != root:
                    return {}
                board_file = board.journal(root)
                if not board_file.is_file() or board_file.resolve(strict=True) != board_file:
                    return {}
                message_id = int(reply)
                matches = [m for m in board.entries(root) if m["id"] == message_id]
                if (len(matches) != 1 or str(matches[0].get("thread")) != thread
                        or self.reader.draft_version(matches[0]) != version):
                    return {}
                out.update(thread=thread, reply_version=version)
            elif shown_project(cwd) != root:
                return {}
            elif cwd != root:
                out["cwd"] = str(cwd)
            return out if self._copy_version(root, cwd) == folder else {}
        except (OSError, ValueError, RuntimeError):
            return {}  # The page needs no filesystem error or details of another folder.

    def conv_root(self, pid: str) -> tuple[Path, str]:
        """The folder of a board the page shows (by project id): never a path the page sends."""
        if not _PID.fullmatch(pid or ""):
            raise ValueError("bad project id")
        if pid not in self.boards:
            with self.lock:
                self.remember_boards(collect(self.p, self.project, self.days, self.reader, quota_wait=False))
        if pid not in self.boards:
            raise FileNotFoundError("no conversation for that project")
        return self.boards[pid]

    def conversation(self, pid: str) -> dict:
        root, name = self.conv_root(pid)
        with self.lock:
            return conversation(self.reader, root, self.reader.cfg(), pid, name)

    def prepare_say(self, want: dict) -> dict:
        """The person's reply, first step: check it (a string, not empty, at most SAY_MAX characters: longer is
        refused, nothing is cut), find the thread and the message it answers (default: the thread's last), and
        answer what will be written, with a one-time nonce. Nothing is written yet."""
        text = want.get("text")
        if not isinstance(text, str):
            raise ValueError("text: a string")
        if not text.strip():
            raise ValueError("an empty message")
        if len(text) > SAY_MAX:
            raise ValueError(f"at most {SAY_MAX} characters, this has {len(text)}: nothing was sent or cut")
        root, _ = self.conv_root(str(want.get("project") or ""))
        thread = want.get("thread")
        if not isinstance(thread, str) or not thread:
            raise ValueError("thread: a name")
        msgs = [e for e in board.entries(root) if str(e.get("thread")) == thread]   # a fresh read, read only
        if not msgs:
            raise LookupError("that thread is not on the board: reload")
        rid = want.get("reply_to")
        if rid is None:
            parent = msgs[-1]
        else:
            if isinstance(rid, bool) or not isinstance(rid, int):
                raise ValueError("reply_to: a message id")
            parent = next((e for e in msgs if e.get("id") == rid), None)
            if parent is None:
                raise LookupError("that message is not in this thread: reload")
        to = board.norm(_reply_address(parent), allow_all=True)
        nonce = secrets.token_urlsafe(18)
        now = time.time()
        with self.lock:
            self.says = {k: v for k, v in self.says.items() if v["until"] > now}
            if len(self.says) >= 20:
                raise LookupError("too many unconfirmed replies: wait a minute")
            self.says[nonce] = {"root": root, "thread": thread, "reply_to": parent["id"], "to": to, "text": text,
                                "until": now + ACT_TTL_S}
        return {"nonce": nonce, "thread": thread, "reply_to": parent["id"], "to": to, "chars": len(text),
                "cmd": f"ccx reply {parent['id']}", "ttl_s": ACT_TTL_S}

    def run_say(self, nonce: str) -> dict:
        """Second step: write the prepared reply to the board once, as the person (from user, via ui), the way
        `ccx reply` does: board.post, one JSON line; the text is never run."""
        with self.lock:
            job = self.says.pop(nonce, None)          # once
        if not job or job["until"] < time.time():
            raise LookupError("this confirmation has expired or was used: press reply again")
        e = board.post(job["root"], "user", job["to"], job["text"], thread=job["thread"], reply_to=job["reply_to"],
                       via="ui", max_machine=_max_machine(self.reader.cfg()))
        log = self.p.state / "ui-actions.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time(), "say": {"thread": e["thread"], "id": e["id"], "to": e["to"],
                                                            "reply_to": e["reply_to"], "chars": len(e["text"])},
                                 "via": "ui"}, ensure_ascii=False) + "\n")
        return {"ok": True, "posted": {k: e[k] for k in ("id", "thread", "to", "reply_to", "via")}}

    def _ledger_rows(self) -> list[dict]:
        """`ledger.rows`, read incrementally; copies, so marking them leaves what the reader keeps as it was read."""
        with self.lock:
            return ledger.finish_rows([dict(r) for r in self.reader.records(self.p.ledger, ledger.read_row)])

    def token_flow(self, period: str = "7d", project: str | None = None, tests: bool = False) -> dict:
        """/api/tokens: the "Measured & where tokens go" page (B1). No `project`: the ui's own project when it was
        started with --project; `project=all`: every project, whatever the ui was started with."""
        if project == "all":
            project = None
        elif project is not None and not _PID.fullmatch(project):
            raise ValueError("bad project id")
        elif project is None and self.project:
            project = _pid(shown_root(str(self.project)) or self.project)
        rows = self._ledger_rows()
        now = time.time()
        with self.flow_lock:
            out = self.flow.tokens(rows, period, project, tests, now=now)
        from . import ledger, tokenflow
        cfg = load_config(self.p)
        out["billing"] = {"mode": ledger.billing_config(cfg)["mode"]}
        since = tokenflow.since_of(out["period"], now)
        scratch = scratch_roots(self.p)
        selected = [r for r in rows if not r.get("type") and r.get("run_id") and not r.get("ephemeral")
                    and (r.get("ts") or 0) >= since
                    and (tests or not (ledger.is_eval(r) or is_scratch(r.get("cwd"), scratch)))
                    and (not out["project"] or (shown_root(r.get("cwd")) is not None
                         and _pid(shown_root(r.get("cwd"))) == out["project"]))]
        out["totals"]["quota_units"] = round(sum(ledger.row_quota(r) for r in selected), 6)
        by_id = {r["run_id"]: r for r in selected}
        for task in out["tasks"]:
            for run in task["runs"]:
                run["quota_units"] = ledger.row_quota(by_id[run["run_id"]])
        while len(json.dumps(out, ensure_ascii=False)) > tokenflow.BODY_MAX and out["tasks"]:
            dropped = out["tasks"].pop()
            out["cut"]["tasks"] += 1
            out["cut"]["runs"] += dropped["runs_total"]
            out["cut"]["tokens"] += dropped["tokens"]["total"]
            out["cut"]["usd"] = round(out["cut"]["usd"] + dropped["usd"], 4)
        return out

    def lead_cost(self, agent: str, session: str) -> dict:
        """/api/leadcost: one lead conversation's re-read parts and cache breaks (`ccx lead --breakdown` / `--cache`)."""
        rows = self._ledger_rows()
        with self.flow_lock:
            return self.flow.leadcost(rows, agent, session)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/{'workbench' if self.workbench else ''}#k={self.token}"

    def judge(self, run_id: str) -> dict:
        """judge(), kept while the run's record is unchanged (the page asks again on every redraw of the card)."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
            raise ValueError("bad run id")
        try:
            st = (self.p.runs / run_id / "run.json").stat()
        except OSError:
            raise FileNotFoundError(f"no ccx run {run_id!r}") from None
        key = [(st.st_mtime_ns, st.st_size)]
        for name in ("undo.json", "end.json"):        # end.json is written after the last run.json write
            try:
                sx = (self.p.runs / run_id / name).stat()
                key.append((sx.st_mtime_ns, sx.st_size))
            except OSError:
                key.append(None)
        key = tuple(key)
        hit = self.judged.get(run_id)
        if hit and hit[0] == key:
            return hit[1]
        out = judge(self.p, run_id)
        with self.lock:
            if len(self.judged) > 200:
                self.judged.clear()
            self.judged[run_id] = (key, out)
        return out

    def agent_settings(self) -> dict:
        """Read the switch on navigation so a settings change never replaces an open page. Not under self.lock,
        which /api/data holds while it collects. A config file that cannot be read or parsed (TOMLDecodeError is a
        ValueError) counts as off, so the ordinary home page still opens."""
        try:
            with self.settings_lock:
                cfg = load_config(self.p)
            section = cfg.get("ui") if isinstance(cfg, dict) else None
            return {"enabled": isinstance(section, dict) and section.get("agent_friendly") is True,
                    "lang": ui_lang(cfg)}
        except (OSError, ValueError, TypeError, AttributeError):
            return {"enabled": False, "lang": None}

    def beat(self, now: float | None = None, hidden: bool = False) -> None:
        """The page says it is still open; `hidden` when its tab is in the background (U3)."""
        self.last_beat = now or time.time()
        self.hidden = bool(hidden)

    def idle_for(self, now: float | None = None) -> float:
        now = now or time.time()
        return now - (self.last_beat or self.started)

    def should_stop(self, now: float | None = None) -> bool:
        """60 s without a heartbeat and the server exits; a page whose last word was "hidden" gets HIDDEN_IDLE_S
        (browsers wake a background tab's timers about once a minute), so a closed tab still ends it, later."""
        if not self.last_beat:
            limit = max(self.idle_s, self.first_beat_s)
        else:
            limit = max(self.idle_s, self.hidden_idle_s) if self.hidden else self.idle_s
        return self.idle_for(now) > limit

    def _watch(self):
        observed = 0.0
        while not self._done.wait(1.0):
            with self.lock:
                self._drop_expired(time.time())
            if not self.workbench and time.time() - observed >= 5:
                try:
                    self.observe_runs()
                except (OSError, ValueError):          # run.json may be replaced while a process finishes
                    pass
                observed = time.time()
            if self.should_stop():
                self.why_stopped = "page closed" if self.last_beat else "page never opened"
                self.httpd.shutdown()
                return

    def serve(self) -> str:
        self._done = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()
        try:
            self.httpd.serve_forever(poll_interval=0.5)
        finally:
            self._done.set()
            self.httpd.server_close()
        return self.why_stopped or "stopped"

    def stop(self):
        self.why_stopped = "stopped"
        self.httpd.shutdown()


def export(p: Paths, out: Path, project: Path | None = None, days: float = 7) -> Path:
    """A static snapshot: one HTML file with the page, its strings and the data; no server, no polling."""
    data = collect(p, project, days)
    page = _static("index.html").decode("utf-8")
    page = re.sub(r'<script\b[^>]*\bsrc="/panels/[^"]+\.js"[^>]*></script>', "", page)
    css = _static("app.css").decode("utf-8")
    js = _static("app.js").decode("utf-8")
    strings = _static("strings.json").decode("utf-8")

    def inline_json(obj_text: str) -> str:      # nothing in the data can close the script element
        return obj_text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page = page.replace('<link rel="stylesheet" href="/app.css">', f"<style>{css}</style>")
    page = page.replace('<script src="/app.js"></script>',
                        f'<script type="application/json" id="ccx-strings">{inline_json(strings)}</script>'
                        f'<script type="application/json" id="ccx-snapshot">'
                        f'{inline_json(json.dumps(data, ensure_ascii=False, default=list))}</script>'
                        f"<script>{js}</script>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


def _decided(rec: dict, row: dict | None) -> bool:
    """Accepted or rejected by the person or the lead: not ccx's probable verdict, and not two that disagree."""
    said = {v["ok"] for v in (rec.get("verdict"), row)
            if isinstance(v, dict) and type(v.get("ok")) is bool and not v.get("soft")}
    return len(said) == 1


def _moved_on(open_ids: list, recs: dict, verdicts: dict, scratch: list) -> set:
    """Run ids that a later run of the same work was accepted or rejected for: nobody waits on them any more
    (#1195). "The same work" and "later" are the workbench's rule (workbench_history.same_work), over the runs the
    workbench would show; a run that rule cannot place keeps waiting. No git, no writes."""
    from . import workbench_history
    from .workspace import worktree_repo
    # Resolving folders is what costs (this runs at every session start): do it only where the records' own links
    # join a waiting run to a judged one. These links are wider than the rule's, so nothing it would join is lost.
    links: dict = {}
    for rid, rec in recs.items():
        keys = [x for x in (rec.get("resumed_from"), rec.get("review_of")) if x and isinstance(x, str)]
        if rec.get("task") and rec.get("step"):
            keys.append((str(rec["task"]), str(rec["step"])))
        for key in keys:
            links.setdefault(rid, []).append(key)
            links.setdefault(key, []).append(rid)

    def reached(start):
        seen, todo = set(), list(start)
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo += links.get(x, ())
        return seen

    decided = {rid for rid, rec in recs.items() if _decided(rec, verdicts.get(rid))}
    near = reached(open_ids) & reached(decided)
    observed, roots = {}, {}
    for rid, rec in recs.items():
        cwd = rec.get("cwd")
        if rid not in near or rec.get("run_id") != rid or rec.get("dismissed") \
                or not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        try:
            if cwd not in roots:
                # a ccx worktree counts as its repository, so a redo done in one is still seen
                roots[cwd] = None if is_scratch(worktree_repo(cwd) or cwd, scratch) else project_root(cwd)
        except (OSError, ValueError, RuntimeError):
            continue
        if roots[cwd] and not is_eval({**rec, "no_ab": (rec.get("route") or {}).get("no_ab")}):
            observed[rid] = roots[cwd], rec
    _, groups = workbench_history.same_work(observed)
    return {rid for group, latest in groups if latest in decided for rid in group if rid != latest}


def waiting(p: Paths, days: float = 7, rd: Reader | None = None) -> int:
    """How many recent runs wait for the person (for the session-start line), evaluation runs left out, and runs a
    later, judged run of the same work replaced. Reads run records and the ledger; only where a waiting run is linked
    to a judged one does it also find their project roots and read `.git` files. Starts no git process."""
    now = time.time()
    once, rd = rd is None, rd or Reader(p)
    files, stamps = [], []
    for f in p.runs.glob("*/run.json"):
        try:
            st = f.stat()
        except OSError:
            continue
        if st.st_mtime >= now - days * 86400:
            files.append(f)
            stamps.append((str(f), st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns))
    try:
        st = p.ledger.stat()
        book = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
    except OSError:
        book = None
    key = (days, book, tuple(sorted(stamps)))
    if rd._waiting and rd._waiting[0] == key:
        return rd._waiting[1]
    verdicts = ledger.read_verdicts(p) if once else ledger.last_verdicts(rd.records(p.ledger, ledger.read_row))
    scratch = scratch_roots(p)
    recs, open_ = {}, []
    for f in files:
        rec = rd.json_file(f)
        if not isinstance(rec, dict) or rec.get("ephemeral") or str(rec.get("label") or "").startswith(INTERNAL):
            continue
        recs[f.parent.name] = rec                    # a redo may still be running, or be judged: see _moved_on
        if is_test(rec, scratch):
            continue                                 # an evaluation, test or dismissed run: nobody waits on it
        if rec.get("state") == "running" or not rec.get("run_id"):
            continue
        if _act(rec, verdicts.get(rec["run_id"]), now, None):
            open_.append(f.parent.name)
    gone = _moved_on(open_, recs, verdicts, scratch) if open_ else set()
    n = sum(rid not in gone for rid in open_)
    if p.ledger not in rd.shut:                      # opened again, it may have the same size and times
        rd._waiting = (key, n)
    return n


WAITING_TTL_S = 600     # the session-start line may be this old: counting reads every recent run record


def waiting_hint(p: Paths, ttl: float = WAITING_TTL_S) -> int:
    """`waiting(p)` for the session-start line, from a small cache in the hub when it is younger than `ttl`.
    Counting reads every run record of the last 7 days; several sessions starting at once on a cold disk ran past
    the start hook's 2 s on it (#1520). The cache is counted again when it is older, or when the ledger changed
    (a run ended, a verdict or a dismissal was recorded). Changes that touch run records but not the ledger show
    up at most `ttl` late: a run folder deleted or edited by hand, a project root removed, a run passing 7 days, a
    resume just started (its run.json is written at once, the ledger line only when it ends). Never raises on a broken cache: it is counted again."""
    from .tailread import write_json
    f = p.state / "waiting-count.json"
    try:
        st = p.ledger.stat()
        book = [st.st_mtime_ns, st.st_size]
    except OSError:
        book = None
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        n = c.get("n") if isinstance(c, dict) else None
        if (type(n) is int and n >= 0 and c.get("ledger") == book
                and 0 <= time.time() - float(c.get("at", 0)) < ttl):
            return n
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    n = waiting(p)
    write_json(f, {"n": n, "at": time.time(), "ledger": book})
    return n


def open_browser(url: str) -> bool:
    import webbrowser
    try:
        return webbrowser.open(url)
    except Exception:  # noqa: BLE001
        return False
