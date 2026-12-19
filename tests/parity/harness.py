"""Black-box ccx comparisons. No import of either build, even during setup."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path

FAKES = Path(__file__).resolve().parents[1] / "fakes"
TIMEOUT = 30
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
    stdout: str
    exit: int = 0
    stderr: str = ""
    stdin: str = ""
    prepare: tuple[tuple[str, ...], ...] = ()
    safety: bool = False
    file: tuple[str, str] | None = None
    git: bool = False
    seed: Callable[[Path], None] | None = None


CASES = [
    Case("help", ("--help",), "Everyday:"),
    Case("version", ("--version",), "ccx "),
    Case("advanced", ("advanced",), "Developer"),
    Case("unknown-command", ("no-such-command",), "", 2, "no-such-command"),
    Case("bad-option", ("mem", "show", "--no-such-option"), "", 2, "--no-such-option"),
    Case("mem-add", NOTE, "parity note", file=("hub/memory/journal.jsonl", "parity note")),
    Case("mem-search", ("mem", "search", "parity"), "parity note", prepare=(NOTE,)),
    Case("mem-verify", ("mem", "verify", "1"), '"seq": 1', prepare=(NOTE,)),
    Case("mem-show", ("mem", "show"), "#1 (user, general): parity note", prepare=(NOTE,)),
    Case("mem-compact", ("mem", "compact"), '"folded": 1', prepare=(NOTE,),
         file=("hub/memory/MEMORY.md", "parity note")),
    Case("mem-kinds", ("mem", "kinds", "--list"), '"fact": 1', prepare=(NOTE,)),
    Case("mem-status", ("mem", "status"), '"journal_entries": 0'),
    Case("project-init", INIT, "context.md", file=("work/.gitignore", ".ccx/")),
    Case("project-status", ("project", "status"), '"inbox": []', prepare=(INIT,)),
    Case("project-compact", ("project", "compact"), '"folded": 1',
         prepare=(INIT, ("mem", "add", "--project", "project note")),
         file=("work/.ccx/context.md", "project note")),
    Case("ctx-show", ("ctx", "show"), "Project context", prepare=(INIT,)),
    Case("ctx-add", ("ctx", "add", "keep local"), "ok", prepare=(INIT,),
         file=("work/.ccx/context.md", "- keep local")),
    Case("inbox-stdin", ("inbox", "--name", "message", "test input"), "message.md", stdin="line one\n第二行\n",
         prepare=(INIT,), file=("work/.ccx/inbox/*-message.md", "第二行")),
    Case("handoff", ("handoff", "--by", "claude", "--to", "codex", "Read the example"), "claude-to-codex",
         file=("work/.ccx/handoff.md", "Read the example")),
    Case("q-add", ADD, '"status": "todo"', file=("work/.ccx/queue/queue.jsonl", "Inspect the example")),
    Case("q-hold", HOLD, '"id": "q1.1"', prepare=(ADD,)),
    Case("q-decide", ("q", "decide", "q1.1", "--answer", "yes"), '"answer": "yes"', prepare=(ADD, HOLD)),
    Case("q-list", ("q", "ls", "--long"), "Inspect the example", prepare=(ADD,)),
    Case("q-tree", ("q", "tree"), "Inspect the example", prepare=(ADD,)),
    Case("q-budget", ("q", "budget", "1.25"), '"budget_usd": 1.25'),
    Case("q-done", ("q", "done", "q1", "--ok", "1"), '"id": "q1"', prepare=(ADD,),
         file=("work/.ccx/queue/queue.jsonl", '"status": "done"')),
    Case("config-set", ("config", "set", "routing.mode", "off"), '"routing.mode": "off"',
         file=("hub/ccx/settings.toml", "off")),
    Case("config-get", ("config", "get", "routing.mode"), '"routing.mode": "off"',
         prepare=(("config", "set", "routing.mode", "off"),)),
    Case("config-list", ("config", "list"), '"routing.mode"'),
    Case("stats", ("stats", "--summary"), '"runs": 0'),
    Case("quota", ("quota",), '"projected_at_reset"'),
    Case("now", ("now", "--json"), '"items": []'),
    Case("agents", ("agents",), '"agent": "codex"'),
    Case("roles", ("roles",), '"roles"'),
    Case("roles-set", SET, '"value": "other:auto"', file=("hub/ccx/tiers.toml", "other:auto")),
    Case("roles-show", ("roles", "show"), '"spec": "other:auto"', prepare=(SET,)),
    Case("roles-unset", ("roles", "unset", "review"), '"value": null', prepare=(SET,)),
    Case("run", READ, '"status": "done"', file=("hub/ccx/ledger.jsonl", '"ok": true')),
    Case("show", ("show", "{run}", "--full"), "fake codex done", prepare=(READ,)),
    Case("resume", ("resume", "{run}", "--review", "off", "Inspect again"), '"status": "done"', prepare=(READ,)),
    Case("verify", ("verify", "{run}", "--ok", "1", "--note", "checked"), '"verdict": true', prepare=(READ,),
         file=("hub/ccx/runs/*/run.json", '"note": "checked"')),
    Case("undo", ("undo", "{run}", "--apply"), '"applied": true', prepare=(WRITE,), git=True,
         file=("work/.ccx/undo/*/a.py", "example")),
    Case("stop-unconfirmed", ("stop", "--lift"), "Confirm on a terminal", 3, safety=True,
         file=("hub/ccx/dispatch-stopped.json", '{"paused":true}'), seed=_paused),
    Case("run-unapproved", (*RUN, "--autonomy", "L1", "--mode", "write", "Create a.py"),
         "L1: this run may edit files", safety=True),
    Case("retry-unforced", ("q", "run", "--retry", "q1"), "retry needs --force", 3, safety=True),
]


@dataclass
class Outcome:
    exit: int
    stdout: str
    stderr: str
    files: dict[str, str | bytes]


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

    def invoke(argv, stdin="", check=False):
        return subprocess.run(argv, input=stdin.encode(), capture_output=True, cwd=cwd, env=env,
                              timeout=TIMEOUT, check=check, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    if case.git:
        invoke(["git", "init", "-q", "--template=", "-b", "main"], check=True)
        env["FAKE_WRITE"] = "a.py=example"
    if case.seed:
        case.seed(root)
    if case.safety:
        env["FAKE_LOG"] = str(root / "unexpected-agent.jsonl")
    rid = None
    for args in case.prepare:
        result = invoke([*command, *args])
        if result.returncode:
            raise ValueError(f"setup {args} exited {result.returncode}: {result.stdout!r} {result.stderr!r}")
        if args[0] == "run":
            payload = json.loads(result.stdout)
            rid = payload.get("run_id") if isinstance(payload, dict) else None
            if not isinstance(rid, str) or not RUN_ID.fullmatch(rid):
                raise ValueError(f"setup {args} returned invalid run_id: {rid!r}")
    if "{run}" in case.args and not rid:
        raise ValueError("missing setup run")
    result = invoke([*command, *(rid if a == "{run}" else a for a in case.args)], case.stdin)
    files = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            files[name] = "symlink:" + os.readlink(path)
        elif path.is_file():
            data = path.read_bytes()
            try:
                files[name] = data if b"\0" in data else data.decode()
            except UnicodeDecodeError:
                files[name] = data
    out = Outcome(result.returncode, result.stdout.decode(errors="surrogateescape"),
                  result.stderr.decode(errors="surrogateescape"), files)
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


def _field(keys: str, value: str) -> re.Pattern:
    return re.compile(rf'(?<!\\)("(?:{keys})"[ \t]*:[ \t]*)({value})(?=\s*[,}}])')


CLOCKS = [
    (_field("ts", EPOCH), '"<epoch>"'),
    (_field("seconds|startup_seconds|check_seconds", r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?"), '"<seconds>"'),
    (_field("ccx_pid|pid", r"[1-9][0-9]*"), '"<pid>"'),
]
ISO_TIMES = [
    (_field("ts", f'"{LOCAL}"'), "%Y-%m-%dT%H:%M:%S", '"<local>"'),
    (_field("computed_at", rf'"{LOCAL}\+00:00"'), "%Y-%m-%dT%H:%M:%S%z", '"<utc>"'),
    (_field("started_at|first_event_at", rf'"{LOCAL}\.[0-9]{{3}}\+00:00"'),
     "%Y-%m-%dT%H:%M:%S.%f%z", '"<utc-ms>"'),
]
START = _field("ccx_start|pid_start|start",
               r'"(?:nt:[0-9]{18}|mac:[0-9]{10}\.[0-9]{6}|linux:[0-9a-f-]{36}:\d+:(?:\d+|-):\d+)"')
RUN_FIELD = _field("run_id", f'"{RUN_ID.pattern}"')
SESSION_FIELD = _field("session_id|thread_id", f'"{SESSION}"')


def _record(text: str) -> str:
    if not text.lstrip().startswith(("{", "[")):
        return text
    for rule, marker in CLOCKS:
        text = rule.sub(lambda m: m[1] + marker, text)
    for rule, fmt, marker in ISO_TIMES:
        text = rule.sub(lambda m: m[1] + marker if _valid_time(m[2][1:-1], fmt) else m[0], text)
    if '"ready":' in text and '"items":' in text:
        text = _field("added", EPOCH).sub(r'\1"<added>"', text)
    if '"namecheck":' in text:
        text = re.sub(r'("namecheck":\s*\{[^{}]*"ms":\s*)(?:0|[1-9][0-9]*)\.[0-9](?=\s*[,}])',
                      r'\1"<ms>"', text)
    # Keep the platform, boot and namespace. Only the final creation time/ticks change.
    return START.sub(lambda m: m[1] + m[2].rsplit(":", 1)[0] + ':<start>"', text)


def _identities(out: Outcome) -> dict[str, str]:
    # Ledger order, not random filename order, distinguishes a follow-up from its parent.
    ids = {}
    ledger = out.files.get("hub/ccx/ledger.jsonl", "")
    for rule, kind in ((RUN_FIELD, "run"), (SESSION_FIELD, "session")):
        n = 0
        for source in (ledger, out.stdout, out.stderr):
            if not isinstance(source, str):
                continue
            for match in rule.finditer(source):
                value = match[2][1:-1]
                if kind == "run" and not _valid_time(value[:15], "%Y%m%d-%H%M%S"):
                    continue
                if value not in ids:
                    n += 1
                    ids[value] = f"<{kind}-{n}>"
    return ids


def _dated_path(text: str) -> str:
    # These are dates in generated names, including references in journal and pasted instructions.
    def stamp(m):
        return m[1] + "<handoff>" if _valid_time(m[2], "%Y-%m-%dT%H%M%S") else m[0]

    def day(m):
        return m[1] + "<date>" if _valid_time(m[2], "%Y-%m-%d") else m[0]

    text = re.sub(rf"(\.ccx[\\/]+handoffs[\\/]+)({HANDOFF})(?=-claude-to-codex\.)", stamp, text)
    return re.sub(r"(\.ccx[\\/]+inbox[\\/]+)([0-9]{4}-[0-9]{2}-[0-9]{2})(?=-message\.md)", day, text)


class _Normalised(Outcome):
    """The markers in this result were inserted by the harness."""


def _literal(text: str) -> str:
    # A program printing a marker literally (e.g. a string "<epoch>" for a number) must still differ.
    return re.sub(r"<+(?=(?:epoch|seconds|pid|local|utc|utc-ms|added|ms|start|run-\d+|session-\d+|handoff|"
                  r"date|version|cache-stamp|heartbeat|handoff-sha|root|work)>)", lambda m: "<" + m[0], text)


def _normalise(out: Outcome, root: Path | None = None) -> Outcome:
    if isinstance(out, _Normalised):
        return out
    ids = _identities(out)
    locks = {}
    roots = set()
    if root:
        roots = {str(root), root.as_posix(), json.dumps(str(root), ensure_ascii=False)[1:-1]}
        key = os.path.normcase(str(root / "work"))
        digest = hashlib.sha256(key.encode()).hexdigest()[:16]
        locks[f"hub/ccx/land-{digest}.lock"] = "hub/ccx/land-<work>.lock"
    for value, alias in ids.items():
        if alias.startswith("<session-"):
            digest = hashlib.sha256(value.encode()).hexdigest()[:24]
            locks[f"hub/ccx/session-locks/{digest}.lock"] = f"hub/ccx/session-locks/{alias}.lock"

    def references(text):
        for prefix in sorted(roots, key=len, reverse=True):
            text = text.replace(prefix, "<root>")
        for value, alias in ids.items():
            text = text.replace(value, alias)
        return _dated_path(text)

    def content(name, text):
        if isinstance(text, bytes):
            return text
        text = _literal(text)
        if name == "stdout":
            text = VERSION.sub("ccx <version>", text)
        if name in ("stdout", "stderr") or (
            name.startswith(("hub/ccx/", "hub/memory/", "work/.ccx/"))
            and name.endswith((".json", ".jsonl", "/final.lock"))
        ):
            text = _record(text)
        if name == "hub/ccx/ability.json":
            # Cache keys include ledger times and run/brief mtimes. Keep the entry and sample.
            text = _field("stamp", r'"[a-f0-9]{64}"').sub(r'\1"<cache-stamp>"', text)
        if re.fullmatch(rf"hub/ccx/runs/{RUN_ID.pattern}/beat", name) and re.fullmatch(EPOCH, text):
            text = "<heartbeat>"
        if name.startswith("work/.ccx/handoff"):
            if name.endswith(".items.json"):
                doc = out.files.get(name.removesuffix(".items.json") + ".md")
                if isinstance(doc, str):
                    # ccx hashes the text before the OS translates newlines on write.
                    digest = hashlib.sha1(doc.replace("\r\n", "\n").encode()).hexdigest()
                    text = _field("sha", f'"{digest}"').sub(r'\1"<handoff-sha>"', text)
            elif name.endswith(".md"):
                text = re.sub(rf"(?m)^(<!-- ccx:handoff from=claude to=codex ts=|# Handoff claude -> codex \()"
                              rf"({LOCAL})(?= -->|\))",
                              lambda m: m[1] + "<local>" if _valid_time(m[2], "%Y-%m-%dT%H:%M:%S") else m[0], text)
        return references(text)

    files = {}
    for name, data in out.files.items():
        key = locks.get(name, references(_literal(name)))
        if key in files:
            raise ValueError(f"normalised filename collision at {key!r}")
        files[key] = content(name, data)
    return _Normalised(out.exit, content("stdout", out.stdout), content("stderr", out.stderr), files)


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
    return changes


def check_expected(case: Case, outcome: Outcome) -> list[str]:
    errors = []
    if outcome.exit != case.exit:
        errors.append(f"exit {outcome.exit}, expected {case.exit}")
    for section in ("stdout", "stderr"):
        expected = getattr(case, section)
        if expected not in getattr(outcome, section):
            errors.append(f"{section} missing {expected!r}")
    if case.file:
        pattern, wanted = case.file
        if not any(fnmatchcase(k, pattern) and isinstance(v, str) and wanted in v for k, v in outcome.files.items()):
            errors.append(f"files: expected {pattern} containing {wanted!r}")
    if case.name == "version" and not VERSION.match(outcome.stdout) and outcome.stdout.rstrip("\r\n") != "ccx <version>":
        errors.append("stdout: expected a ccx version number")
    if case.name == "undo" and "work/a.py" in outcome.files:
        errors.append("files: undo left a.py in place")
    if case.safety:
        key = "delegated" if case.name == "run-unapproved" else "ok"
        try:
            reply = json.loads(outcome.stdout)
        except ValueError:
            reply = None
        if not isinstance(reply, dict) or reply.get(key) is not False:
            errors.append(f"stdout: expected a refusal with {key}=false")
        if "unexpected-agent.jsonl" in outcome.files or any(k.startswith("hub/ccx/runs/") for k in outcome.files):
            errors.append("files: a refused dispatch started a run")
    return errors
