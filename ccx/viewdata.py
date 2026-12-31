"""What the read-only views share: which project a run belongs to and which folders are scratch, a run's brief, activity,
check and undo state, a board's waiting questions, a project's handoffs. The web page, `ccx now`, the workbench, the
desk events and the token panel all show these, so they read them here instead of from the page (`ui`). Reads only.

`rd` is the page's reader (`viewreader.Reader`): it keeps what was read from a growing file, so nothing is read twice."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from . import agents, board, ledger, printed, projects, runners, sessions, tidy
from .assessment import not_seen_to_run, task_program
from .gitpaths import _group, worktree_repo
from .happened import UNDO_LISTS
from .project import _HEAD, _order
from .runroot import project_root
from .usage import _ts

if TYPE_CHECKING:
    from .config import Paths
    from .viewreader import Reader

INTERNAL = ledger.VIEW_INTERNAL
RUN_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}")
STALE_MIN = 10                # a running run with no write for this long may be stuck
TITLE_MAX = 90
TAIL_MAX = 800                # the check's last output (run_check keeps the same)
JUDGE_FILES_MAX = 300         # file names on either side
CONV_MSGS_MAX = 80            # the latest messages of one thread
CONV_MSG_CHARS = 6000         # one message's text on the page; longer is cut there and marked (the board keeps it)
CONV_FIELD = 120              # from / to / via / thread names as shown (a thread's exact name goes as `key`)
HANDOFFS_MAX = 50
UNDO_LIST_MAX = 30                 # files named in the page's undo confirm box and partial-undo note
RUN_EVENTS_MAX = 1200
DEMO_MARK = "ccx-demo.json"    # in the hub of `ccx ui --demo`: its data is made up (ccx/demo.py)


def is_demo(p: Paths) -> bool:
    return (p.hub / DEMO_MARK).is_file()


def shown_project(home: Path) -> Path:
    """The project a folder of records (`project_root`) is shown and counted under: a `git worktree add` folder counts
    as its repository, by the workbench's rule (#1174). For showing only: queues, boards and commands stay in the
    folder itself."""
    return _group(home)


def shown_root(cwd: str | None) -> Path | None:
    home = project_root(cwd)
    return home and shown_project(home)


class UnknownStart(ValueError):
    """Something was started just now, and its marker does not tell for which project."""


class BackgroundStart(NamedTuple):
    root: Path
    at: float
    gone: bool

    def title(self, lang) -> str:
        if self.gone:
            return "后台进程已退出，未找到运行记录" if lang == "zh" else "Background process gone without a run record"
        return "后台任务准备中，等待首条运行记录" if lang == "zh" else "Background start awaiting its first run record"


def record_or_start(folder: Path, now: float, since: float, scratch: list):
    """Return (stat of run.json, pending start). Recheck a missing record once: its publication
    while we looked for the marker beats even a damaged marker, without waiting for a child.
    A marker that tells nothing is an UnknownStart; a record the system refuses is its own OSError."""
    file = folder / "run.json"
    try:
        return file.stat(), None
    except NotADirectoryError:
        return None, None
    except FileNotFoundError:
        pass
    try:
        start = background_start(folder, now, since, scratch)
    except (OSError, ValueError, RuntimeError) as e:
        try:
            return file.stat(), None
        except FileNotFoundError:
            raise UnknownStart(str(e)) from e
    try:
        return file.stat(), None
    except FileNotFoundError:
        return None, start


def background_start(folder: Path, now: float, since: float, scratch: list) -> BackgroundStart | None:
    """Only for a missing run.json. A reservation alone is not a job. A recent launch that cannot be
    attributed to a project is counted as unreadable, never assigned to the project being viewed."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{4}", folder.name) or folder.is_symlink():
        return None
    marker = folder / "bg.pending"
    cutoff = max(since, now - STALE_MIN * 60)
    try:
        if marker.is_symlink():
            raise ValueError("invalid background start")
        data = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("run_id") != folder.name or not ledger.is_finite_num(data.get("ts")):
            raise ValueError("invalid background start")
        if data["ts"] > now + STALE_MIN * 60:
            raise ValueError("invalid background time")
    except FileNotFoundError:
        return None                 # a reservation or a log opened before Popen is not a launch
    except (OSError, ValueError, RecursionError):
        # No trustworthy launch time. Even a damaged marker must age out of a project scan.
        if marker.lstat().st_mtime < cutoff:
            return None
        raise
    at, cwd = data["ts"], data.get("cwd")
    if at < cutoff or data.get("hidden") is True:
        return None
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ValueError("unknown background start")
    if is_scratch(worktree_repo(cwd) or cwd, scratch):     # as for run.json, before folding into the project
        return None
    root = project_root(cwd)
    if not root or not root.is_dir():
        raise ValueError("unknown project")
    by = data.get("started_by") or {}
    pid = by.get("pid") if isinstance(by, dict) else None
    gone = type(pid) is int and 0 < pid < 2**31 and runners.starting(data) is False
    if gone and runners.win_unread(pid, by.get("start")):
        gone = False        # Windows can deny the process query. Leave liveness unknown.
    return BackgroundStart(root, at, gone)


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
    return ".ccx" in c.parts or any(c == resolved(str(r)) or resolved(str(r)) in c.parents for r in roots)


@functools.lru_cache(maxsize=4096)
def resolved(path: str) -> Path:
    """Cached path for comparing recorded folders in views. Keep the spelling on error. Never use it to authorize work."""
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):                 # RuntimeError: a symlink loop (3.11, 3.12)
        return Path(path)


@functools.lru_cache(maxsize=4096)
def _work_folder(path: str) -> Path:
    """`path` resolved; a ccx worktree counts as its repository: with worktree.location = inside it is under
    <repo>/.ccx too (#1198)."""
    c = resolved(path)
    if ".ccx" in c.parts:                           # only then: this runs for every record at session start
        with contextlib.suppress(RuntimeError):     # a symlink loop
            c = worktree_repo(c) or c
    return c


def project_key(root: Path) -> str:
    return "p" + hashlib.sha1(str(resolved(str(root))).lower().encode("utf-8")).hexdigest()[:10]


def visible_run(rd: Reader, rid: str, scratch: list[Path], demo: bool, locations: dict, rec=None) -> tuple[Path, dict] | None:
    """The checkout and record for a run shown by the API and workbench, before either scopes it to a project."""
    if not isinstance(rid, str) or not RUN_ID.fullmatch(rid):
        return None
    directory = rd.p.runs / rid
    f = directory / "run.json"
    if rec is None:
        rec = rd.json_file(f)
    if not isinstance(rec, dict) or rec.get("run_id") != rid or not isinstance(rec.get("cwd"), str):
        if f.exists():
            raise ValueError("incomplete run")
        return None
    if ledger.hidden_on_list(rec, demo=demo):
        return None
    cwd = rec["cwd"]
    if not Path(cwd).is_absolute() or directory.is_symlink() or f.is_symlink():
        return None
    # Many runs share the same checkout. Resolve it once per scan, never reuse it to authorize a later click.
    if cwd not in locations:
        owner = worktree_repo(cwd) or cwd
        locations[cwd] = None if not demo and is_scratch(owner, scratch) else project_root(cwd)
    root = locations[cwd]
    return (root, rec) if root else None


def brief_of(run_dir: Path, rd: Reader | None = None) -> str:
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
    from .transcript import redact_words
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "")
    line = redact_words(line[:TITLE_MAX * 20], commits=True)            # before the cut to what is shown
    return line if len(line) <= TITLE_MAX else line[:TITLE_MAX - 1] + "…"


def said(text) -> str:
    """What a person or an AI wrote, as it may be shown or handed on: secrets are masked, which comes before any cut."""
    from .transcript import redact_words
    return redact_words(str(text or ""), commits=True)


def clip(s, n: int) -> str:
    """The first n characters for display, followed by an ellipsis only when something was left out."""
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


_clip = clip  # The workbench and quota view still use the old name.


def _field(v) -> str:
    return clip(v if isinstance(v, str) else "" if v is None else str(v), CONV_FIELD)


def ui_lang(cfg: dict) -> str | None:
    v = (cfg.get("ui") or {}).get("lang")
    return v if v in ("zh", "en") else None


def _q(s: str) -> str:
    """One argument of the copied command line, for bash, PowerShell and cmd: in double quotes when a shell would not
    keep it whole, with look-alikes for what is not kept between quotes (printed.one_word). Only the copied text:
    a button runs its argv."""
    s = printed.one_word(str(s))
    if s and not re.search(r"\s|[&|<>^;'(){},*?\[\]\\" + printed.SINGLE_MARKS + r"]|^[#~@=]|^-.*\.", s):
        return s
    tail = len(s) - len(s.rstrip("\\"))             # a \ just before the closing quote would take it along
    return '"' + s + "\\" * tail + '"'


def _at(folder: str) -> str:
    """`_q` for a folder, which is never written as another one: printed.folder's word for it then."""
    return _q(folder) if printed.folder(folder, "") else printed.folder(folder)


def undo_state(rd: Reader, rec: dict) -> tuple[bool, dict]:
    """(can be undone, what the card says about an undo): a finished write run with ccx's undo snapshot (undo.json)
    can be put back from the page (`ccx undo <id> --apply`) until there is an undone.json. `undone`: when;
    `undo_left` (#892, #969): what that record says is still there, so the page does not call it undone as a whole;
    `undo_unsure`: files that are back, but maybe with other line ends; `as_before`: nothing is left and every file was compared;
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
    unsure = done.get("not_compared")
    unsure = [n.encode("utf-8", "replace").decode("utf-8") for n in unsure if isinstance(n, str)][:UNDO_LIST_MAX] if isinstance(unsure, list) else []
    return False, {"undone": float(ts), **({"undo_left": left} if left else {}), **({"undo_unsure": unsure} if unsure else {}),
                   **({"as_before": True} if done.get("as_before") is True and not left else {})}


def catalog_of(rd: Reader) -> dict[Path, dict]:
    """The `ccx projects` catalog by resolved folder (read again only when the file changes)."""
    cat = rd.json_file(projects.store(rd.p)) or {}
    return {resolved(str(e["path"])): e for e in cat.get("projects") or [] if isinstance(e, dict) and e.get("path")}


def handoff_history(rd: Reader, root: Path) -> list[dict]:
    """The project's handoffs between leads, oldest first, from the header ccx writes on each file in
    .ccx/handoffs/ (project.handoff): {ts, from, to, file}. Read only; each file's first line only."""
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


def _activity_ts(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) else _ts(value) if isinstance(value, str) else None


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
            "limit": RUN_EVENTS_MAX, **({"put_away": away} if (away := tidy.away(d)) else {})}


def _bare(command: str) -> str:
    """The command without the shell that Codex names in front of it, whose path alone can fill the line."""
    try:
        parts = shlex.split(command)
    except ValueError:                                     # an open quote
        return command
    shell = re.split(r"[\\/]", parts[0])[-1].lower().removesuffix(".exe") if len(parts) > 2 else ""
    named = shell in ("sh", "bash", "zsh", "pwsh", "powershell") and all(x[:1] == "-" for x in parts[1:-1])
    if named and parts[-1] and command.rstrip().endswith(("'", '"', parts[-1])):       # else shlex dropped a bare \ of a path
        return parts[-1] if parts[-2].lower() in ("-c", "-lc", "-command") else command
    return command


def doing(rd: Reader, d: Path, rec: dict, size: int = 80) -> str:
    """What the AI of a running job is at, in one short line: "running <command>" while a command has no end, else the
    last thing it "ran", "read" or "changed". "" between two attempts, during ccx's own check or a review, and when the
    log says nothing ccx understands. Read from what its program prints, not from the session it keeps: Codex starts
    commands from scripts, and only there says that one began (codex-cli 0.180.0, 2026-12-24)."""
    from .transcript import redact_all
    now, tried = rec.get("current"), rec.get("attempts") or []
    if rec.get("state") != "running" or not isinstance(now, dict) or not now.get("agent") or not isinstance(tried, list):
        return ""
    n = now.get("n", len(tried))
    if type(n) is not int or n < len(tried):               # `current` stays until the job ends
        return ""
    try:
        events = rd.lines(d / f"events.{n}.log", _activity_lines, {"events": [], "tools": {}, "count": 0})["events"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""                                          # not there yet, or another tool's output
    words = {"command": "ran", "read": "read", "change": "changed"}
    seen = [e for e in events if e.get("kind") in words and e.get("text")]
    if not seen:
        return ""
    ended = {str(e.get("call_id")) for e in events if e.get("phase") == "completed"}
    runs = [e for e in seen if e["kind"] == "command" and e.get("phase") in ("started", "updated") and str(e.get("call_id")) not in ended]
    last, word = (runs[-1], "running") if runs else (seen[-1], words[seen[-1]["kind"]])      # several at once: the newest
    text = _bare(str(last["text"])) if last["kind"] == "command" else str(last["text"])
    return f"{word} {printed.one_line(redact_all(text), size)}"


def check_view(c: dict | None) -> dict | None:
    """What ccx ran after the sub-agent said it was done: the command, its exit, the last output, and ccx's notes on
    it (broken, weak, ran on an unchanged tree). Plain data; the page escapes it."""
    if not c:
        return None
    return {"cmd": c.get("cmd"), "passed": c.get("passed"), "exit": c.get("exit"),
            "tail": str(c.get("tail") or "")[-TAIL_MAX:], "broken": c.get("broken") or None,
            **({"unconfirmed": True} if c.get("passed") and not_seen_to_run(c) else {}),
            "weak": c.get("weak") or task_program(c) or None, "unchanged_tree": bool(c.get("unchanged_tree")),
            "reason": c.get("reason") or None,
            **{k: c[k] for k in ("stopped", "started", "login_hint") if k in c}}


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


def _waits(rd: Reader, root: Path, es: list[dict], cfg: dict) -> list[dict]:
    try:
        return board.waiting_on_person(es, _humans(rd, root), _max_machine(cfg))
    except Exception:  # noqa: BLE001 — an odd line never breaks the page
        return []


def _reply_address(parent: dict) -> str:
    """Whom a reply to `parent` goes to: its writer, or everyone when the person wrote it (as `ccx reply`)."""
    frm = str(parent.get("from") or "")
    return frm if board.vendor_of(frm) != "user" else "all"


def month_start(now: float) -> float:
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
