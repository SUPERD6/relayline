"""Black-box ccx comparisons. No import of either build, even during setup."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path

FAKES = Path(__file__).resolve().parents[1] / "fakes"
TIMEOUT = 30
PS = ["ps", "-A", "-o", "pid=", "-o", "ppid="]
RUN = ("run", "--from", "claude", "--to", "codex", "--tier", "T2",
       "--no-escalate", "--no-fallback", "--no-ab", "--review", "off")
READ = (*RUN, "--mode", "read", "Inspect the example")
WRITE = (*RUN, "--mode", "write", "--no-worktree", "Create a.py")
NOTE = ("mem", "add", "--by", "user", "--kind", "fact", "parity note")
ADD = ("q", "add", "Inspect the example", "--minutes", "4", "--mode", "read")
HOLD = ("q", "hold", "q1", "--question", "Proceed?", "--options", "yes,no")
SET = ("roles", "set", "review", "other:auto")
INIT = ("project", "init")


def _paused(root: Path) -> None:
    marker = root / "hub/ccx/dispatch-stopped.json"
    marker.parent.mkdir()
    marker.write_text('{"paused":true}', encoding="utf-8", newline="")


@dataclass(frozen=True)
class Case:
    name: str
    args: tuple[str, ...]
    stdout: str | dict
    exit: int = 0
    stderr: str = ""
    stdin: str = ""
    prepare: tuple[tuple[str, ...], ...] = ()
    safety: bool = False
    file: tuple[str, str | dict] | None = None
    git: bool = False
    seed: Callable[[Path], None] | None = None
    readiness_cache: bool = False


LEDGER = "hub/ccx/ledger.jsonl"
READY = "hub/ccx/agent-readiness.json"
QUEUE = "work/.ccx/queue/queue.jsonl"
META = "hub/memory/journal-meta.jsonl"
QUESTION = {"id": "q1.1", "question": "Proceed?", "options": ["yes", "no"]}
ANSWER = {**QUESTION, "answer": "yes"}
MEMORY = {"seq": 1, "text": "parity note", "kind": "fact"}
CONTEXT = "# 项目上下文 / Project context"
STATE_NOT_CHECKED: dict[str, str] = {}

CASES = [
    Case("help", ("--help",), "Everyday:"),
    Case("version", ("--version",), ""),
    Case("advanced", ("advanced",), "Developer:"),
    Case("unknown-command", ("no-such-command",), "", 2, "no-such-command"),
    Case("bad-option", ("mem", "show", "--no-such-option"), "", 2, "--no-such-option"),
    Case("mem-add", NOTE, MEMORY, file=("hub/memory/journal.jsonl", MEMORY)),
    Case("mem-search", ("mem", "search", "parity"), {"hits": [MEMORY]}, prepare=(NOTE,),
         file=(META, {"seq": 1, "ev": "used", "via": "search"})),
    Case("mem-verify", ("mem", "verify", "1"), {"seq": 1, "ev": "verify"}, prepare=(NOTE,),
         file=(META, {"seq": 1, "ev": "verify"})),
    Case("mem-show", ("mem", "show"), "- #1 (user, general): parity note", prepare=(NOTE,)),
    Case("mem-compact", ("mem", "compact"), {"folded": 1}, prepare=(NOTE,),
         file=("hub/memory/MEMORY.md", "- parity note")),
    Case("mem-kinds", ("mem", "kinds", "--list"), {"counts": {"fact": 1}}, prepare=(NOTE,)),
    Case("mem-status", ("mem", "status"), {"journal_entries": 0}),
    Case("project-init", INIT, {"gitignore_added": (".ccx/inbox/",)}, file=("work/.ccx/context.md", CONTEXT)),
    Case("project-status", ("project", "status"), {"inbox": []}, prepare=(INIT,)),
    Case("project-compact", ("project", "compact"), {"folded": 1},
         prepare=(INIT, ("mem", "add", "--project", "project note")),
         file=("work/.ccx/context.md", "- project note")),
    Case("ctx-show", ("ctx", "show"), CONTEXT, prepare=(INIT,)),
    Case("ctx-add", ("ctx", "add", "keep local"), "ok", prepare=(INIT,),
         file=("work/.ccx/context.md", "- keep local")),
    Case("inbox-stdin", ("inbox", "--name", "message", "test input"), {"journal": {"topic": "inbox"}},
         stdin="line one\n第二行\n", prepare=(INIT,), file=("work/.ccx/inbox/*-message.md", "line one\n第二行\n")),
    Case("handoff", ("handoff", "--by", "claude", "--to", "codex", "Read the example"), {"to": "codex"},
         file=("work/.ccx/handoff.md", "Read the example")),
    Case("q-add", ADD, {"id": "q1", "status": "todo"},
         file=(QUEUE, {"ev": "add", "id": "q1", "title": "Inspect the example"})),
    Case("q-hold", HOLD, QUESTION, prepare=(ADD,), file=(QUEUE, {"ev": "update", "questions": [QUESTION]})),
    Case("q-decide", ("q", "decide", "q1.1", "--answer", "yes"), ANSWER, prepare=(ADD, HOLD),
         file=(QUEUE, {"ev": "update", "questions": [ANSWER]})),
    Case("q-list", ("q", "ls", "--long"), {"items": [{"title": "Inspect the example"}]}, prepare=(ADD,)),
    Case("q-tree", ("q", "tree"), "q1 todo        Inspect the example", prepare=(ADD,)),
    Case("q-budget", ("q", "budget", "1.25"), {"budget_usd": 1.25}, file=(QUEUE, {"ev": "meta", "budget_usd": 1.25})),
    Case("q-done", ("q", "done", "q1", "--ok", "1"), {"id": "q1"}, prepare=(ADD,),
         file=(QUEUE, {"ev": "update", "id": "q1", "status": "done", "verdict": True})),
    Case("config-set", ("config", "set", "routing.mode", "off"), {"routing.mode": "off"},
         file=("hub/ccx/settings.toml", {"routing": {"mode": "off"}})),
    Case("config-get", ("config", "get", "routing.mode"), {"routing.mode": "off"},
         prepare=(("config", "set", "routing.mode", "off"),)),
    Case("config-list", ("config", "list"), {"routing.mode": {"value": "auto"}}),
    Case("stats", ("stats", "--summary"), {"spend": {"runs": 0}}),
    Case("quota", ("quota",), {"projected_at_reset": {}}),
    Case("now", ("now", "--json"), {"items": []}),
    Case("agents", ("agents",), {"agents": ({"agent": "codex", "installed": True},)}),
    Case("roles", ("roles",), {"roles": []}),
    Case("roles-set", SET, {"value": "other:auto"}, file=("hub/ccx/tiers.toml", {"roles": {"review": "other:auto"}})),
    Case("roles-show", ("roles", "show"), {"roles": [{"spec": "other:auto"}]}, prepare=(SET,)),
    Case("roles-unset", ("roles", "unset", "review"), {"value": None}, prepare=(SET,),
         file=("hub/ccx/tiers.toml", {"roles": {}})),
    Case("run", READ, {"status": "done"}, file=(LEDGER, {"ok": True, "status": "done"})),
    Case("show", ("show", "{run}", "--full"), {"result": {"summary": "fake codex done"}}, prepare=(READ,)),
    Case("resume", ("resume", "{run}", "--review", "off", "Inspect again"), {"status": "done"}, prepare=(READ,),
         file=("hub/ccx/runs/*/run.json", {"result": {"status": "done"}, "resume_chain": 1})),
    Case("verify", ("verify", "{run}", "--ok", "1", "--note", "checked"), {"verdict": True}, prepare=(READ,),
         file=("hub/ccx/runs/*/run.json", {"verdict": {"ok": True, "note": "checked"}})),
    Case("undo", ("undo", "{run}", "--apply"), {"applied": True}, prepare=(WRITE,), git=True,
         file=("work/.ccx/undo/*/a.py", "example")),
    Case("stop-unconfirmed", ("stop", "--lift"),
         {"ok": False, "error": "Confirm on a terminal or use `ccx stop --lift --yes`."},
         3, safety=True, seed=_paused),
    # Routing records the named CLI's readiness before the L1 approval gate.
    Case("run-unapproved", (*RUN, "--autonomy", "L1", "--mode", "write", "Create a.py"),
         {"delegated": False, "why": "L1: this run may edit files, and edits wait for the person"},
         safety=True, readiness_cache=True),
    Case("retry-unforced", ("q", "run", "--retry", "q1"),
         {"ok": False, "error": "retry needs --force and --reason with one non-empty line"}, 3, safety=True),
]


@dataclass(frozen=True)
class Link:
    tag: int
    target: str


Snapshot = dict[str, str | bytes | Link]


@dataclass
class Outcome:
    exit: int
    stdout: str
    stderr: str
    files: Snapshot
    before: Snapshot | None = None
    tree: dict[str, int] | None = None      # every entry, also folders, with its type and permissions
    tree_before: dict[str, int] | None = None


def _tree(root: Path) -> dict[str, int]:
    found = {".": root.stat().st_mode}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            info = path.lstat()
            found[path.relative_to(root).as_posix()] = info.st_mode
            if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_reparse_tag", 0):
                pending.append(path)
    return found


def _snapshot(root: Path) -> Snapshot:
    files = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(root).as_posix()
            info = path.lstat()
            tag = getattr(info, "st_reparse_tag", 0)
            if tag or stat.S_ISLNK(info.st_mode):  # Includes Windows junctions on Python 3.11.
                files[name] = Link(tag, os.readlink(path))
            elif stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                data = path.read_bytes()
                try:
                    files[name] = data if b"\0" in data else data.decode()
                except UnicodeDecodeError:
                    files[name] = data
            else:
                raise ValueError(f"unsupported filesystem entry: {name}")
    return files


def _descendants(top: int) -> list[int]:
    children = {}
    if sys.platform.startswith("linux"):    # a small container may have no ps
        for path in Path("/proc").glob("[0-9]*/stat"):
            with contextlib.suppress(OSError):              # ended meanwhile
                parent = int(path.read_text(errors="replace").rpartition(")")[2].split()[1])
                children.setdefault(parent, []).append(int(path.parent.name))
    else:
        try:
            for row in subprocess.run(PS, capture_output=True, text=True, check=True, timeout=10).stdout.splitlines():
                pid, parent = map(int, row.split())
                children.setdefault(parent, []).append(pid)
        except (OSError, ValueError, subprocess.SubprocessError):
            return []                       # no usable ps: the process group is still ended
    found = [top]
    for pid in found:
        found += children.get(pid, [])
    return found[1:]


def _invoke(argv, cwd, env, stdin="", check=False):
    windows = os.name == "nt"
    flags = 0
    if windows:
        import ctypes as ct
        k = ct.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = ct.c_void_p
        flags = subprocess.CREATE_NO_WINDOW | 0x4  # CREATE_SUSPENDED: no child can escape before assignment.
    with tempfile.TemporaryFile() as source:    # not a pipe: a child that never reads it must not outlast the timeout
        source.write(stdin.encode())
        source.seek(0)
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=source, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=not windows, creationflags=flags)
    job = None
    assigned = False
    try:
        if windows:
            job = ct.c_void_p(k.CreateJobObjectW(None, None))
            handle = ct.c_void_p(int(proc._handle))
            assigned = job and k.AssignProcessToJobObject(job, handle)
            if not assigned:
                raise ct.WinError(ct.get_last_error())
            if ct.WinDLL("ntdll").NtResumeProcess(handle):
                raise OSError("could not resume child in its private job")
        stdout, stderr = proc.communicate(timeout=TIMEOUT)
    except BaseException:
        if windows:
            if assigned:
                k.TerminateJobObject(job, 1)
            else:
                proc.kill()  # Still suspended, with no descendants.
        else:
            # The process group, and what ccx started in a session of its own (an agent): found by parent links, read
            # while the parents are alive. Only one in another session whose parent had already ended is missed.
            for pid in _descendants(proc.pid):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        raise
    finally:
        if job:
            k.CloseHandle(job)
    result = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
    if check:
        result.check_returncode()
    return result


def _canonical(path: Path) -> Path:
    # Mirror workspace.canonical without loading either ccx (important for installed builds).
    name = str(path.resolve())
    if name.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + name[8:])
    return Path(name.removeprefix("\\\\?\\"))


def _environment(root: Path) -> dict[str, str]:
    # Allowlist: no caller identity, run flags, API credentials, Git overrides or Python import paths.
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
           if k in os.environ}
    git = shutil.which("git")
    if not git:
        raise FileNotFoundError("Git is needed for project discovery and undo")
    env.update(PATH=os.pathsep.join((str(Path(git).parent), str(Path(sys.executable).parent))),
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CEILING_DIRECTORIES=str(root), GIT_ALLOW_PROTOCOL="",
               GIT_TERMINAL_PROMPT="0", CCX_CONFIG=str(root / "config.toml"), CCX_NO_LOCATE="1",
               CCX_NO_AUTO_ARCHIVE="1", CCX_DSH_DESKTOP="closed", CCX_ZSTD_DECODER="none",
               CCX_HOOK_TIMEOUT_S="0", CCX_AB_RATE="0", COLUMNS="100")
    for name, variables in {
        "home": ("HOME", "USERPROFILE"), "hub": ("CCX_HUB",), "codex": ("CODEX_HOME", "CODEX_SQLITE_HOME"),
        "claude": ("CLAUDE_CONFIG_DIR",), "dsh": ("DSH_HOME",), "temp": ("TEMP", "TMP", "TMPDIR"),
        "appdata": ("APPDATA",), "local": ("LOCALAPPDATA",),
    }.items():
        (root / name).mkdir()
        env.update(dict.fromkeys(variables, str(root / name)))
    for agent in ("codex", "claude", "dsh", "gemini", "antigravity"):
        fake = FAKES / f"fake_{agent}.py"
        if not fake.is_file():
            raise FileNotFoundError(fake)
        env[f"CCX_{agent.upper()}_BIN"] = str(fake)
    return env


def run_case(exe: list[str], case: Case, workdir: Path, raw=False) -> Outcome:
    root = _canonical(Path(workdir))
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError(f"case directory must be empty: {root}")
    env = _environment(root)
    cwd = root / "work"
    cwd.mkdir()
    # Stop project.find_root at this folder even if the temporary directory is inside another project.
    (cwd / ".git").mkdir()
    command = [str(Path(shutil.which(exe[0]) or exe[0]).absolute()), *exe[1:]]

    if case.git:
        _invoke(["git", "init", "-q", "--template=", "-b", "main"], cwd, env, check=True)
        env["FAKE_WRITE"] = "a.py=example"
    if case.seed:
        case.seed(root)
    if case.safety:
        env["FAKE_LOG"] = str(root / "unexpected-agent.jsonl")
    rid = None
    for args in case.prepare:
        result = _invoke([*command, *args], cwd, env)
        if result.returncode:
            raise ValueError(f"setup {args} exited {result.returncode}: {result.stdout!r} {result.stderr!r}")
        if args[0] == "run":
            payload = json.loads(result.stdout)
            rid = payload.get("run_id") if isinstance(payload, dict) else None
            if not isinstance(rid, str) or not RUN_ID.fullmatch(rid):
                raise ValueError(f"setup {args} returned invalid run_id: {rid!r}")
    if "{run}" in case.args and not rid:
        raise ValueError("missing setup run")
    before, tree_before = _snapshot(root), _tree(root)
    result = _invoke([*command, *(rid if a == "{run}" else a for a in case.args)], cwd, env, case.stdin)
    out = Outcome(result.returncode, result.stdout.decode(errors="surrogateescape"),
                  result.stderr.decode(errors="surrogateescape"), _snapshot(root), before, _tree(root), tree_before)
    return out if raw else _normalise(out, root)


# Replace only values, preserving spaces, field order, line endings, repetitions and nulls.
RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}")
SESSION = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
EPOCH = r"[1-9][0-9]{9}(?:\.[0-9]+)?"
LOCAL = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
HANDOFF = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}"
VERSION = re.compile(r"\Accx ([0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?)(?=(?:\r?\n)?\Z)")


def _valid_time(value: str, fmt: str) -> bool:
    try:
        datetime.strptime(value, fmt)
        return True
    except ValueError:
        return False


RUN_FILE = re.compile(rf"hub/ccx/runs/({RUN_ID.pattern})/(.+)")
DURATION = r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?"
PROCESS_START = r'"(?:nt:[0-9]{18}|mac:[0-9]{10}\.[0-9]{6}|linux:[0-9a-f-]{36}:\d+:(?:\d+|-):\d+)"'
# Scalar tokens and object keys, matched only after the JSON parser accepts the record.
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"(?:\s*:)?|[-0-9.eE+]+|true|false|null')


def _object(text):
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


def _identities(out: Outcome) -> dict[str, str]:
    # Ledger order distinguishes a follow-up from its parent. Never bless an extra ID in the answer.
    ids = {}
    ledger = out.files.get(LEDGER, "")
    rows = ledger.split("\n") if isinstance(ledger, str) and ledger else [out.stdout]
    for key, kind, pattern in (("run_id", "run", RUN_ID), ("session_id", "session", SESSION)):
        n = 0
        for line in rows:
            value = _object(line).get(key)
            if not isinstance(value, str) or not re.fullmatch(pattern, value) or value in ids:
                continue
            if kind == "run" and not _valid_time(value[:15], "%Y%m%d-%H%M%S"):
                continue
            n += 1
            ids[value] = f"<{kind}-{n}>"
    return ids


def _rules(name, obj, ids):
    # Paths mirror the producing record. A timeout buried anywhere else is configuration.
    run = RUN_FILE.fullmatch(name)
    rid = obj.get("run_id")
    if name == LEDGER and isinstance(rid, str) and rid in ids:
        if obj.get("type") in ("verify", "undo"):
            return {"ts": "epoch"}
        if "attempts" in obj and "type" not in obj:
            return {"ts": "epoch", "seconds": "seconds", "startup_seconds": "seconds", "check_seconds": "seconds"}
    if run and run[1] in ids:
        if run[2] == "final.lock":
            return {"ts": "epoch", "pid": "pid", "start": "start"}
        if run[2] == "undone.json":
            return {"ts": "epoch"}
    if (name == "stdout" or (run and run[2] == "run.json" and rid == run[1])) and isinstance(rid, str) and rid in ids:
        if not isinstance(obj.get("attempts"), list):
            return {"ts": "epoch"}
        return {"ts": "epoch", "ccx_pid": "pid", "pid": "pid", "ccx_start": "start", "pid_start": "start",
                "attempts": [{"seconds": "seconds", "startup_seconds": "seconds",
                              "started_at": "utc-ms", "first_event_at": "utc-ms"}],
                "verdict": {"ts": "epoch"}, "namecheck": {"ms": "ms"}}
    if name == READY:
        return {"codex": {"ts": "epoch"}}
    if name == "hub/ccx/ability.json":
        return {"entries": {rid: {"stamp": "cache-stamp"} for rid in ids if RUN_ID.fullmatch(rid)}}
    if name == QUEUE and obj.get("ev") in ("add", "meta", "update"):
        return {"ts": "epoch"}
    if name in ("stdout", META, "hub/memory/journal.jsonl", "hub/memory/journal.archive.jsonl",
                "work/.ccx/journal.jsonl", "work/.ccx/journal.archive.jsonl") and {"seq", "by"} <= obj.keys():
        return {"ts": "local"}
    if name == "stdout":
        if {"saved", "journal"} <= obj.keys():
            return {"journal": {"ts": "local"}}
        if {"project", "incomplete_sessions", "items"} <= obj.keys():
            return {"computed_at": "utc"}
        if {"ready", "items", "budget_usd"} <= obj.keys():
            return {"items": [{"added": "added"}]}
    return {}


def _scalar_rules(obj, rules):
    if isinstance(obj, dict):
        for key, child in obj.items():
            yield from _scalar_rules(child, rules.get(key) if isinstance(rules, dict) else None)
    elif isinstance(obj, list):
        for child in obj:
            yield from _scalar_rules(child, rules[0] if isinstance(rules, list) else None)
    else:
        yield rules if isinstance(rules, str) else None


FORMATS = {"epoch": EPOCH, "added": EPOCH, "seconds": DURATION, "ms": r"(?:0|[1-9][0-9]*)\.[0-9]",
           "pid": r"[1-9][0-9]*", "start": PROCESS_START, "cache-stamp": r'"[a-f0-9]{64}"',
           "local": f'"{LOCAL}"', "utc": rf'"{LOCAL}\+00:00"', "utc-ms": rf'"{LOCAL}\.[0-9]{{3}}\+00:00"'}
DATES = {"local": "%Y-%m-%dT%H:%M:%S", "utc": "%Y-%m-%dT%H:%M:%S%z", "utc-ms": "%Y-%m-%dT%H:%M:%S.%f%z"}


def _record(name, text, ids):
    if name == "stdout" and (tail := re.search(r"\r?\n\r?\nlogs: ", text)):
        return _record(name, text[:tail.start()], ids) + text[tail.start():]
    obj = _object(text)
    rules = _rules(name, obj, ids)
    if not rules:
        return text
    # Traverse in JSON order but edit the original spans, preserving spelling and whitespace.
    matches = [m for m in TOKEN.finditer(text) if not m[0].endswith(":")]
    fields = list(_scalar_rules(obj, rules))
    if len(matches) != len(fields):  # e.g. duplicate keys
        return text
    for m, field in reversed(list(zip(matches, fields))):
        if not field or not re.fullmatch(FORMATS[field], m[0]):
            continue
        if field in DATES and not _valid_time(m[0][1:-1], DATES[field]):
            continue
        prefix = m[0].rsplit(":", 1)[0] + ":" if field == "start" else '"'
        text = text[:m.start()] + prefix + f'<{field}>"' + text[m.end():]
    return text


def _dated_paths(files):
    # Bind references only to real generated files, including each handoff's optional sidecar.
    paths = {}
    for folder, pattern, fmt, kind in (
        ("inbox", r"([0-9]{4}-[0-9]{2}-[0-9]{2})-message\.md", "%Y-%m-%d", "date"),
        ("handoffs", rf"({HANDOFF})-claude-to-codex\.md", "%Y-%m-%dT%H%M%S", "handoff"),
    ):
        n = 0
        for name in sorted(files):
            m = re.fullmatch(rf"work/\.ccx/{folder}/{pattern}", name)
            if not m or not isinstance(files[name], str) or not _valid_time(m[1], fmt):
                continue
            n += 1
            rel = name.removeprefix("work/")
            paths[rel] = rel.replace(m[1], f"<{kind}-{n}>")
            sidecar = rel[:-3] + ".items.json"
            if folder == "handoffs" and "work/" + sidecar in files:
                paths[sidecar] = paths[rel][:-3] + ".items.json"
    return paths


class _Normalised(Outcome):
    """The markers in this result were inserted by the harness."""


def _literal(text: str) -> str:
    # A program printing a marker literally (e.g. a string "<epoch>" for a number) must still differ.
    return re.sub(r"<+(?=(?:epoch|seconds|pid|local|utc|utc-ms|added|ms|start|run-\d+|session-\d+|handoff-\d+|"
                  r"date-\d+|version|cache-stamp|heartbeat|handoff-sha|root|root-text|root-json-text|work)>)", lambda m: "<" + m[0], text)


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _normalise(out: Outcome, root: Path | None = None) -> Outcome:
    if isinstance(out, _Normalised):
        return out
    ids = _identities(out)
    paths = _dated_paths(out.files)
    locks = {}
    raw = {str(root), root.as_posix()} if root else set()
    escaped = {json.dumps(path, ensure_ascii=ascii_only)[1:-1] for path in raw for ascii_only in (True, False)}
    if root:
        key = os.path.normcase(str(root / "work"))
        digest = hashlib.sha256(key.encode()).hexdigest()[:16]
        locks[f"hub/ccx/land-{digest}.lock"] = "hub/ccx/land-<work>.lock"
    for value, alias in ids.items():
        if alias.startswith("<session-"):
            digest = hashlib.sha256(value.encode()).hexdigest()[:24]
            locks[f"hub/ccx/session-locks/{digest}.lock"] = f"hub/ccx/session-locks/{alias}.lock"

    def roots(text, valid):
        # How the folder is written counts too: in JSON only the escaped way is right, and text that is no JSON gets
        # other marks, so that a wrongly escaped answer does not turn into the right one here.
        def put(part, spellings, mark):
            for spelling in sorted(spellings, key=len, reverse=True):
                part = part.replace(spelling, mark)
            return part

        if valid:
            return put(text, escaped, "<root>")
        # A JSON string inside plain text, e.g. path="...", may escape; anything else there is meant as it stands.
        text = re.sub(r'"(?:[^"\\]|\\.)*"', lambda m: put(m[0], escaped, "<root-json-text>"), text)
        return put(text, raw, "<root-text>")

    def references(text, original=None):
        was = text if original is None else original    # the marks put in before this are no JSON
        if _is_json(was):
            text = roots(text, True)
        else:
            text = "\n".join(roots(line, _is_json(w)) for line, w in zip(text.split("\n"), was.split("\n"), strict=True))
        for value, alias in ids.items():
            text = text.replace(value, alias)
        for rel, alias in paths.items():
            for sep in ("/", "\\", "\\\\"):
                path = re.escape(rel.replace("/", sep))
                text = re.sub(path + r"(?![\w.-])", lambda _: alias.replace("/", sep), text)
        return text

    def content(name, text):
        if isinstance(text, bytes):
            return text
        if isinstance(text, Link):
            return Link(text.tag, references(_literal(text.target)))
        original = text
        text = _literal(text)
        if name == "stdout":
            text = VERSION.sub("ccx <version>", text)
        if name.endswith(".jsonl"):
            text = "\n".join(_record(name, line, ids) for line in text.split("\n"))
        elif name == "stdout" or name.endswith((".json", "/final.lock")):
            text = _record(name, text, ids)
        if re.fullmatch(rf"hub/ccx/runs/{RUN_ID.pattern}/beat", name) and re.fullmatch(EPOCH, text):
            text = "<heartbeat>"
        if name == "work/.ccx/handoff.md" or (name.removeprefix("work/") in paths and "/handoffs/" in name):
            if name.endswith(".items.json"):
                doc = out.files.get(name.removesuffix(".items.json") + ".md")
                if isinstance(doc, str):
                    # ccx hashes the text before the OS translates newlines on write.
                    digest = hashlib.sha1(doc.replace("\r\n", "\n").encode()).hexdigest()
                    if _object(text).get("sha") == digest:
                        text = re.sub(rf'("sha"\s*:\s*)"{digest}"', r'\1"<handoff-sha>"', text, count=1)
            elif name.endswith(".md"):
                def header(m):
                    rel = f".ccx/handoffs/{m[2].replace(':', '')}-claude-to-codex.md"
                    if rel in paths and name in ("work/.ccx/handoff.md", "work/" + rel):
                        return m[1] + Path(paths[rel]).name.removesuffix("-claude-to-codex.md")
                    return m[0]

                text = re.sub(rf"(?m)^(<!-- ccx:handoff from=claude to=codex ts=|# Handoff claude -> codex \()"
                              rf"({LOCAL})(?= -->|\))", header, text)
        return references(text, original)

    def snapshot(entries, value=content):
        if entries is None:
            return None
        files = {}
        for name, data in entries.items():
            key = locks.get(name, references(_literal(name)))
            if key in files:
                raise ValueError(f"normalised filename collision at {key!r}")
            files[key] = value(name, data)
        return files

    def mode(name, bits):
        return bits

    return _Normalised(out.exit, content("stdout", out.stdout), content("stderr", out.stderr), snapshot(out.files),
                       snapshot(out.before), snapshot(out.tree, mode), snapshot(out.tree_before, mode))


@dataclass(frozen=True)
class Difference:
    section: str
    detail: str

    def __str__(self):
        return f"{self.section}: {self.detail}"


def _change(left, right) -> str:
    if isinstance(left, (str, bytes)) and type(left) is type(right):
        index = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
        window = slice(max(0, index - 25), index + 70)
        return f"offset {index}: {left[window]!r} != {right[window]!r}"
    return f"{left!r} != {right!r}"


def diff(a: Outcome, b: Outcome) -> list[Difference]:
    # Public callers may construct Outcomes directly without run_case.
    a, b = _normalise(a), _normalise(b)
    changes = []
    for section in ("exit", "stdout", "stderr"):
        left, right = getattr(a, section), getattr(b, section)
        if left != right:
            changes.append(Difference(section, _change(left, right)))
    for name in sorted(a.files.keys() | b.files.keys()):
        if name not in a.files or name not in b.files:
            detail = "only in A" if name in a.files else "only in B"
        elif a.files[name] != b.files[name]:
            detail = _change(a.files[name], b.files[name])
        else:
            continue
        changes.append(Difference("files", f"{name}: {detail}"))
    left, right = a.tree or {}, b.tree or {}
    for name in sorted(left.keys() | right.keys()):
        if left.get(name) != right.get(name) and (name in a.files) == (name in b.files):    # else said above
            modes = " != ".join("missing" if m is None else stat.filemode(m) for m in (left.get(name), right.get(name)))
            changes.append(Difference("files", f"{name}: {modes}"))
    return changes


def _matches(actual, expected):
    """Typed field equality. Lists are ordered and complete, a singleton tuple asks for one member."""
    if isinstance(expected, tuple):
        return isinstance(actual, list) and any(_matches(item, expected[0]) for item in actual)
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict) and expected:
        return all(k in actual and _matches(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list) and expected:
        return len(actual) == len(expected) and all(_matches(a, e) for a, e in zip(actual, expected))
    return actual == expected


def _file_matches(name, data, expected):
    if not isinstance(data, str):
        return False
    if isinstance(expected, str):
        if "\n" in expected:
            return data.replace("\r\n", "\n") == expected
        return expected in data.splitlines()
    try:
        if name.endswith(".toml"):
            return _matches(tomllib.loads(data), expected)
        if name.endswith(".jsonl"):
            data = data.rstrip("\r\n").rsplit("\n", 1)[-1]
        return _matches(json.loads(data), expected)
    except ValueError:
        return False


def _readiness(data):
    row = _object(data).get("codex")
    if not isinstance(row, dict):
        return False
    ts, home = row.get("ts"), row.get("home")
    if ts != "<epoch>" and not re.fullmatch(EPOCH, json.dumps(ts)):
        return False
    if not isinstance(home, str) or Path(home).name != "codex":
        return False
    expected = {"ts": ts, "home": home, "binary": str(FAKES / "fake_codex.py"), "installed": True,
                "logged_in": None, "login_state": "unknown", "ready": False, "source": "file existence",
                "why": "codex: no login file found; keychain or env login possible"}
    return data == json.dumps({"codex": expected})


def check_expected(case: Case, outcome: Outcome) -> list[str]:
    errors = []
    if outcome.exit != case.exit:
        errors.append(f"exit {outcome.exit}, expected {case.exit}")
    text = outcome.stdout
    if case.name == "version":
        if not VERSION.match(text) and text.rstrip("\r\n") != "ccx <version>":
            errors.append("stdout: expected a ccx version number")
    elif isinstance(case.stdout, dict):
        if case.name == "show":
            text = re.split(r"\r?\n\r?\nlogs: ", text, 1)[0]
        reply = _object(text)
        if not _matches(reply, case.stdout):
            errors.append(f"stdout: expected fields {case.stdout!r}")
        if case.name == "inbox-stdin":
            name = "work/" + str(reply.get("saved"))
            if not fnmatchcase(name, case.file[0]) or not _file_matches(name, outcome.files.get(name), case.file[1]):
                errors.append("stdout: saved does not point to the inbox file")
        if case.name == "handoff":
            top, _, rel = str(reply.get("handoff")).replace("\\", "/").rpartition("/work/")
            if isinstance(outcome, _Normalised) and top not in ("<root>", "<root-text>") or not rel.startswith(".ccx/handoffs/") or "work/" + rel not in outcome.files or outcome.files["work/" + rel] != outcome.files.get("work/.ccx/handoff.md"):
                errors.append("stdout: handoff does not point to the saved history")
    elif case.stdout and case.stdout not in text.splitlines():
        errors.append(f"stdout missing line {case.stdout!r}")
    if case.stderr and not re.search(r"(?<![\w-])" + re.escape(case.stderr) + r"(?![\w-])", outcome.stderr):
        errors.append(f"stderr missing {case.stderr!r}")
    before = outcome.before or {}
    if case.file:
        pattern, wanted = case.file
        if not any(fnmatchcase(k, pattern) and v != before.get(k) and _file_matches(k, v, wanted)
                   for k, v in outcome.files.items()):
            errors.append(f"files: expected a change to {pattern} with {wanted!r}")
    if case.name == "undo" and "work/a.py" in outcome.files:
        errors.append("files: undo left a.py in place")
    if case.safety:
        after = outcome.files.copy()
        tree = (outcome.tree or {}).copy()
        if case.readiness_cache and READY not in before:
            tree.pop(READY, None)
            folder = READY.rpartition("/")[0]
            if folder not in (outcome.tree_before or {}):
                tree.pop(folder, None)      # made for the record
            if not _readiness(after.pop(READY, None)):
                errors.append(f"files: expected only the Codex availability record in {READY}")
        if after != outcome.before or tree != (outcome.tree_before or {}):
            errors.append("files: state changed despite refusal")
    return errors
