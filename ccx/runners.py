"""Run an agent CLI headless and read what comes back: the parts every agent shares. What differs per tool (its
command line, its output, where its files are, what it can do) lives in ccx/agents/<name>.py."""
from __future__ import annotations

import json
import locale
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from .config import loads_deep_safe


LAUNCHER_VARS = ("CCX_RUN_ID", "CCX_LEAD_VIEW", "CCX_DISCUSS_ID", "CCX_COPY_ADDED")


def without_launcher_vars(env: Mapping[str, str]) -> dict[str, str]:
    """Copy an environment without ccx's detached-launch controls.

    These identify the launcher process or select its log output. Inheriting them in checks or agent CLIs
    can bind nested runs to the wrong receipt or change their default output (notably CCX_LEAD_VIEW=full).
    Other settings, including the intentional CCX_DEPTH / CCX_ROLE / CCX_PARENT_RUN identity, stay intact.
    Match case-insensitively on every platform because Windows treats environment names that way.
    """
    return {key: value for key, value in env.items() if key.upper() not in LAUNCHER_VARS}


def real_objects(env: Mapping[str, str] | None = None, attrs: str | None = None) -> dict[str, str]:
    """`env` (default: this process's) for a git that reads the objects themselves, not what `git replace` shows in
    their place: a run's start, what its review is given and what is merged are then the same content. `attrs`: the
    commit whose .gitattributes a diff goes by, not the working tree's (git 2.41+; an older git ignores it). Every git
    call that makes a run's worktree, records or compares its content, or merges it goes through here."""
    return {**(os.environ if env is None else env), "GIT_NO_REPLACE_OBJECTS": "1",
            **({"GIT_ATTR_SOURCE": attrs} if attrs else {})}


def decode_output(data: bytes) -> str:
    """Text an agent CLI wrote (its stdout, stderr or an output file), without losing a character (#335).

    UTF-8 first (what Codex, Claude and DeepSeek write). A line that is mostly UTF-8 with a stray bad byte stays
    UTF-8; a line with more bad bytes than valid UTF-8 characters is tried in this machine's locale encoding
    (cp936/GBK on a Chinese Windows, where a CLI that follows the code page writes it). Bytes still undecodable are
    kept visible as \\xNN instead of becoming U+FFFD, which could never be turned back (best effort: a fragment of
    such a line that happens to be valid UTF-8 is shown as that character). Newlines are normalised the way
    text-mode pipes did (\\r\\n and \\r become \\n)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        loose = data.decode("utf-8", errors="surrogateescape")       # bad bytes become U+DC80..U+DCFF
        bad = sum(1 for c in loose if "\udc80" <= c <= "\udcff")
        good = sum(1 for c in loose if ord(c) > 127) - bad
        text = None
        if good <= bad:
            try:
                text = data.decode(locale.getpreferredencoding(False))
            except (UnicodeDecodeError, LookupError):
                pass
        if text is None:
            text = "".join(f"\\x{ord(c) - 0xDC00:02x}" if "\udc80" <= c <= "\udcff" else c for c in loose)
    return text.replace("\r\n", "\n").replace("\r", "\n")


AUTH_HINTS = ("401", "unauthorized", "not logged in", "login", "authenticate", "api key")
QUOTA_HINTS = ("429", "rate limit", "rate_limit", "usage limit", "quota", "resource_exhausted", "too many requests",
               "limit reached", "credits", "exhausted your capacity")
# an account out of allowance or money, said without any of the words above: Claude Code's "You've hit your weekly limit"
# (or daily, Opus, ...), Codex's "You hit your spend cap", agy's "prepaid balance is insufficient", Anthropic's "credit
# balance is too low". DeepSeek's "Insufficient Balance" counts only with its 402: the words alone are everyday payment code
_OUT_OF_ALLOWANCE = re.compile(r"hit your (?:\S+ ){0,2}(?:limit|cap)\b|prepaid balance|credit balance is too low"
                               r"|\b402\b.{0,60}?insufficient balance", re.I)
# limits that are no account's allowance, so nobody is out of quota ("Disk quota exceeded" is EDQUOT, "Disc" on macOS);
# of the token limits only the one on a single answer: "daily token limit reached" is the account's
_NOT_ACCOUNT = re.compile(r"\bdis[ck] quota\b|\b(?:tool[ -](?:calls?|use)|watch(?:er)?|context(?: window| length)?"
                          r"|(?:output|max(?:imum)?)[ -]tokens?|steps?|turns?|file size) limit\b(?: reached\b)?", re.I)


MODEL_HINTS = ("model is not supported", "is not supported when using", "model_not_found", "model not found",
               "does not exist or you do not have access", "unsupported model", "not available for your",
               "invalid model", "unknown model")


def match_hint(text: str, hints: tuple[str, ...]) -> tuple[str, int] | None:
    """Return the first matching hint and its position, preserving hint-list priority.

    Text hints keep substring matching; numeric hints reject adjacent ASCII letters/digits so ASCII identifiers
    and longer numbers cannot look like HTTP statuses. Non-ASCII text, underscores and punctuation are valid boundaries.
    """
    low = (text or "").lower()
    for hint in hints:
        numeric = hint.isdigit()
        # Keep numeric offsets in the original text; lowercasing can expand a letter (e.g. U+0130).
        source = (text or "") if numeric else low
        i = source.find(hint)
        while i != -1:
            end = i + len(hint)
            if not numeric or (
                (i == 0 or not (source[i - 1].isascii() and source[i - 1].isalnum()))
                and (end == len(source) or not (source[end].isascii() and source[end].isalnum()))
            ):
                return hint, i
            i = source.find(hint, i + 1)
    return None


def quota_hint(text: str) -> tuple[str, int] | None:
    """The words that say the account is out of allowance, and where they are in `text`; None when nothing does."""
    text = _NOT_ACCOUNT.sub(lambda m: " " * len(m.group()), text or "")        # same length: positions stay valid
    hit = match_hint(text, QUOTA_HINTS)
    if hit:
        return hit
    m = _OUT_OF_ALLOWANCE.search(text)
    return (m.group().lower(), m.start()) if m else None


def classify(text: str) -> str:
    if match_hint(text, MODEL_HINTS):
        return "model"          # this account can't use this model: try another model, not a stronger effort
    if quota_hint(text):
        return "quota"
    if match_hint(text, AUTH_HINTS):
        return "auth"
    return "error"


_WIN_PATHEXT = ".COM;.EXE;.BAT;.CMD"
_LAUNCH_EXTS = (".exe", ".com")        # what CreateProcess itself adds to a bare name; .cmd/.bat go through cmd.exe


def which(name: str, path: str | None = None, exts: tuple[str, ...] | None = None) -> str | None:
    """`shutil.which` that never finds a program through the current directory on Windows (#727).

    A task repository is untrusted: a `node.exe` / `claude.cmd` / `git.exe` it carries must not win over the
    program on PATH. `shutil.which` searches "." first on Windows in Python 3.11, and in 3.12+ unless
    NeedCurrentDirectoryForExePath says no (that is the `NoDefaultCurrentDirectoryInExePath` environment variable,
    which we cannot ask every user to set); passing `path=` does not help in any of them. So on Windows the PATH
    directories are walked here and the answer is an absolute path. Only absolute PATH entries are searched: an
    empty entry, "." , a relative directory, a drive-relative `C:bin`, a root-relative `\\bin` (no drive) and an unexpanded `%VAR%\\bin` would all
    resolve against the current directory or its drive (and Python 3.11 and 3.13 disagree on whether `\\bin` is
    absolute), so only an entry with a drive letter or a UNC share is searched and the rest are skipped.

    Differences from `shutil.which`, besides the current directory: a PATHEXT that is unset or empty falls back to
    `.COM;.EXE;.BAT;.CMD` (shutil's default is longer); a name that already ends in one of those extensions is tried
    as written only; double quotes around a PATH entry are removed; and `exts`, when given, replaces PATHEXT
    (`exe_path` passes `.exe`/`.com`). A name with a directory part or a drive (`.\\x`, `C:\\x`) is an explicit path
    and goes to `shutil.which` unchanged, as does everything on Linux and macOS."""
    if os.name != "nt" or os.path.isabs(name) or any(c in name for c in "/\\:"):
        return shutil.which(name, path=path)
    raw = os.environ.get("PATH", "") if path is None else path
    wanted = exts if exts is not None else tuple((os.environ.get("PATHEXT") or _WIN_PATHEXT).split(";"))
    wanted = tuple(e for e in wanted if e)
    low = name.lower()
    names = [name] if any(low.endswith(e.lower()) for e in wanted) else [name + e for e in wanted]
    seen: set[str] = set()
    for d in raw.split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not (os.path.splitdrive(d)[0] and os.path.isabs(d)) or os.path.normcase(d) in seen:
            continue
        seen.add(os.path.normcase(d))
        for n in names:
            cand = os.path.join(d, n)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


_EXE_CACHE: dict[tuple[str, str], str] = {}


def exe_path(name: str) -> str:
    """What to put first in an argv that starts a helper program by its bare name (`git`, `taskkill`...). On Windows
    that is the absolute path of an `.exe`/`.com` on PATH: a bare name handed to `subprocess` is searched for in the
    parent process's current directory too (measured: a planted `gh.exe` ran when the parent had no
    `NoDefaultCurrentDirectoryInExePath` in its own environment), and a `.cmd`/`.bat` is never chosen, because Python
    starts those through cmd.exe without escaping the arguments. Raises FileNotFoundError when there is none
    (what `subprocess` would have raised). Elsewhere the name itself: nothing changes on Linux and macOS."""
    if os.name != "nt":
        return name
    key = (name, os.environ.get("PATH", ""))
    hit = _EXE_CACHE.get(key)
    if hit and os.path.isfile(hit):
        return hit
    found = which(name, exts=_LAUNCH_EXTS)
    if not found:
        raise FileNotFoundError(f"{name} (.exe) not found on PATH")
    _EXE_CACHE[key] = found
    return found


def _adapter(agent: str):
    try:
        from .agents import NAMES, get
        return get(agent) if agent in NAMES else None
    except Exception:  # noqa: BLE001
        return None


def command_name(agent: str) -> str:
    ad = _adapter(agent)
    return (ad.command if ad else "") or agent


def path_bin(agent: str) -> str | None:
    """The agent's program on PATH, by the name its adapter gives."""
    name = command_name(agent)
    return which(name) or (which(name + ".cmd") if os.name == "nt" else None)


def find_bin(agent: str) -> str | None:
    override = os.environ.get(f"CCX_{agent.upper()}_BIN")
    if override == "none":                    # as if it were not installed (practice.py), whatever is on PATH
        return None
    if override:
        if os.name == "nt" and not os.path.isabs(override) and not any(c in override for c in "/\\:"):
            return which(override)             # a bare program name: PATH decides, never the current directory
        return override
    found = path_bin(agent)
    if found or os.environ.get("CCX_NO_LOCATE"):     # tests set it: never find a real CLI by itself
        return found
    ad = _adapter(agent)                  # not on PATH: the adapter may know where its app keeps it
    return ad.locate() if ad and ad.locate else None


def bin_argv(agent: str) -> list[str]:
    """argv prefix for the agent. Overrides may be 'python path/to/fake.py'."""
    b = find_bin(agent)
    if not b:
        raise FileNotFoundError(
            f"{command_name(agent)} CLI not found on PATH. Install it or set CCX_{agent.upper()}_BIN.")
    if b.endswith(".py"):
        import sys
        return [sys.executable, b]
    return [b]


@lru_cache(maxsize=None)
def cli_version(agent: str) -> str:
    """First line of `<agent> --version`, "" when unknown. Cached per process."""
    try:
        r = subprocess.run([*bin_argv(agent), "--version"], capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout.strip().splitlines() or [""])[0] if r.returncode == 0 else ""


@dataclass
class Invocation:
    argv: list[str]
    stdin: str
    cwd: Path
    last_message_file: Path | None = None
    spill_dir: Path | None = None        # where a long --settings JSON goes as a file (#585); None = always inline
    settings_file: Path | None = None    # the file ccx wrote for `--settings` (the credential guard may rewrite it)
    receipt: dict | None = None          # task and dispatch IDs of this launch, for delegate.run


@dataclass
class Outcome:
    ok: bool
    session_id: str | None = None
    result: dict | None = None
    raw_text: str = ""
    usage: dict = field(default_factory=dict)
    cost_usd: float | None = None
    error: str | None = None
    auth_problem: bool = False
    kind: str = "ok"            # ok | quota | auth | error | timeout
    retry_after: str | None = None
    permission_denials: int | None = None   # tool calls the CLI refused (Claude's result event); None: not reported
    stalled: bool = False       # kind "timeout" because no stdout line came for stall_sec (run.stall_minutes)
    # #392 timing (None: the process never started, or no stdout line came): when the CLI process started and when
    # its first stdout line arrived, wall clock (UTC ISO 8601); startup_seconds is the gap on a monotonic clock. That
    # line is usually the CLI's start event (Claude's system init, Codex's thread.started): process start-up, not the
    # first model request's latency; a non-JSON warning line printed first counts as well
    started_at: str | None = None
    first_event_at: str | None = None
    startup_seconds: float | None = None
    # #817 (Claude only, never written to a record): the last request's own usage (`result.usage`) when `usage` above
    # is the session's `modelUsage` totals; None when `usage` came from `result.usage` alone (no modelUsage), which a
    # resumed session must not have an earlier total subtracted from
    cumulative_from: dict | None = None
    # #1691 (never written to a record): what the steps of this process added up to (all 0: none said), when `usage` is
    # a total that counts a resumed conversation from its start (Antigravity's `result`)
    own_usage: dict | None = None
    receipt: dict | None = None  # IDs returned over the CLI, None when there was no worker report
    usage_unsaid: bool = False   # it worked and never said what it used: its cost is unknown, however it ended
    exit_code: int | None = None        # what the program ended with; None: it never started (never written to a record)


# Usage is normalized to the same four buckets for every agent (billing differs per bucket):
#   input_tokens        fresh, uncached input
#   cache_write_tokens  input written to the prompt cache (Anthropic bills 1.25x input for 5-minute,
#                       2x for 1-hour entries; cache_write_1h_tokens is the 1-hour part)
#   cached_input_tokens input read from the cache (~0.1x input)
#   output_tokens       output incl. reasoning
# OpenAI/Codex reports cached tokens INSIDE input_tokens; Anthropic reports them separately.
def usage_dict(fresh=0, write=0, write_1h=0, cached=0, out=0) -> dict:
    return {"input_tokens": int(fresh), "cache_write_tokens": int(write), "cache_write_1h_tokens": int(write_1h),
            "cached_input_tokens": int(cached), "output_tokens": int(out)}


def _json_from_text(text: str) -> dict | None:
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    try:
        v = loads_deep_safe(t)
        return v if isinstance(v, dict) else None
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a != -1 and b > a:
            try:
                v = loads_deep_safe(t[a:b + 1])
                return v if isinstance(v, dict) else None
            except ValueError:
                return None
    return None




def _first_session_id(agent: str, line: str) -> str | None:
    try:
        ev = loads_deep_safe(line)
    except ValueError:
        return None
    if not isinstance(ev, dict):        # valid JSON but not an event (`[]`, `3`, `null`, ...): no session id (#1099)
        return None
    if agent == "codex" and ev.get("type") == "thread.started":
        return ev.get("thread_id")
    if agent != "codex":
        return ev.get("session_id") or ev.get("conversation_id")      # agy's own name for it
    return None


def group_flags() -> dict:
    """Popen arguments that start a child in its own process group, so it and everything it starts (a .cmd shim's
    real CLI, the CLI's own tool processes) can be stopped together by kill_tree."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


ASK_TIMEOUT = 15                # seconds for one such question (seen: 2 to 4.3)
ASK_IN_OWN_GROUP = True         # False in agents/acp_client.py, itself a run's process: what stops the run ends the question too


def converse(argv: list[str], send: list[dict], done, *, env: dict, timeout: float) -> list[str]:
    """Start a program that answers without a model, write `send` to it (one JSON object a line), and return its
    output lines up to the first one `done` accepts, or all of them; TimeoutError after `timeout` seconds. It runs in an
    empty folder. Its input is closed when it is done; if it does not end by that, or is late, it is killed with what it
    started (on Windows not what outlives a parent that has already ended; without a group of its own, on POSIX, only
    the program itself: the rest goes with the caller's group)."""
    import queue
    import tempfile
    import threading
    lines: queue.Queue = queue.Queue()

    def read():
        # in a thread: a program it left behind can hold the output open after it has ended (Windows cannot find such
        # an orphan by its parent), and the caller must not wait for that one
        try:
            for line in proc.stdout:
                lines.put(line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        lines.put(None)
    with tempfile.TemporaryDirectory(prefix="ccx-ask-", ignore_cleanup_errors=True) as tmp:
        until = time.monotonic() + timeout
        proc = subprocess.Popen(argv, cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                **(group_flags() if ASK_IN_OWN_GROUP else {}))
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        out: list[str] = []
        try:
            try:
                for message in send:
                    proc.stdin.write(json.dumps(message) + "\n")
                if send:
                    proc.stdin.flush()
                else:
                    proc.stdin.close()
            except OSError:                # it ended at once: what it printed says why
                pass
            while True:
                try:
                    left = until - time.monotonic()
                    if left <= 0:          # also for one that never stops printing
                        raise queue.Empty
                    line = lines.get(timeout=left)
                except queue.Empty:
                    kill_tree(proc.pid)
                    raise TimeoutError(f"no answer within {timeout:g} s") from None
                if line is None:
                    return out
                out.append(line)
                if done(line):
                    return out
        finally:
            try:
                proc.stdin.close()         # the end of its input is its sign to stop
            except OSError:
                pass
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                if not kill_tree(proc.pid):
                    proc.kill()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    pass
            reader.join(1)
            if not reader.is_alive():
                proc.stdout.close()


def kill_tree(pid: int | None) -> bool:
    """Kill a process started with group_flags() and every process under it: Windows `taskkill /T /F`, POSIX its
    process group (start_new_session makes the group id the child's pid, and the group outlives its leader)."""
    if not pid:
        return False
    try:
        if os.name == "nt":
            r = subprocess.run([exe_path("taskkill"), "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=30)
            return r.returncode == 0
        import signal
        os.killpg(int(pid), signal.SIGKILL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


# #911: a Windows Job Object around a check's process tree, so a timeout or `ccx stop` also ends the orphans that
# `taskkill /T` cannot find (their parent already exited). No limit is set: not kill-on-close (what a check that ended
# normally leaves running keeps running) and not breakaway-OK (Git Bash would take every child out of the job).
# Each helper returns a reason instead of raising, so a machine without jobs falls back to kill_tree alone.
_JOB_API = None                 # (kernel32, ctypes) once prepared, or the exception that stopped it


def _job_api():
    global _JOB_API
    if _JOB_API is None:
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)    # private: windll's shared prototypes stay as they are
            k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.AssignProcessToJobObject.restype = k.TerminateJobObject.restype = k.CloseHandle.restype = wintypes.BOOL
            k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            _JOB_API = (k, ctypes)
        except Exception as e:  # noqa: BLE001 — no job, today's kill
            _JOB_API = e
    return _JOB_API


def _tree_job_new():
    """(a new Job Object handle, "") on Windows, made before the check's Popen; (None, why) if it cannot be made.
    Linux (#959): (a _TreeMark, "") when /proc can be read as ours, else (None, why). (None, "") elsewhere."""
    if _linux():
        why = _proc_scan_unavailable()
        return (None, why) if why else (_TreeMark(), "")
    if os.name != "nt":
        return None, ""
    try:
        api = _job_api()
        if isinstance(api, Exception):
            return None, f"{type(api).__name__}: {api}"
        k, ct = api
        h = k.CreateJobObjectW(None, None)
        return (h, "") if h else (None, f"CreateJobObjectW failed (winerror {ct.get_last_error()})")
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def _tree_job_add(job, pid: int) -> str:
    """Put a just-started process in the job; "" or why not. The caller's Popen still holds the process, so the pid is
    not anyone else's. Linux: notes when the root started instead, and always gives "" (no fallback: the caller's
    poll() for one is Windows only)."""
    if isinstance(job, _TreeMark):
        job.start, job.pgrp = _start_of(pid), pid
        return ""
    try:
        k, ct = _JOB_API
        h = k.OpenProcess(0x0101, False, int(pid))                  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not h:
            return f"OpenProcess failed (winerror {ct.get_last_error()})"
        try:
            if not k.AssignProcessToJobObject(job, h):
                return f"AssignProcessToJobObject failed (winerror {ct.get_last_error()})"
        finally:
            k.CloseHandle(h)
        return ""
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def _tree_job_end(job) -> None:
    """End every process in the job; the handle stays open (closed once, by _tree_job_close). Harmless to repeat.
    Linux: nothing (#959 only reports what is left, it ends nothing)."""
    if isinstance(job, _TreeMark):
        return
    try:
        _JOB_API[0].TerminateJobObject(job, 1)
    except Exception:  # noqa: BLE001
        pass


def _tree_job_close(job) -> None:
    """Close the handle; the processes in the job keep running (no kill-on-close). Linux: nothing to close."""
    if isinstance(job, _TreeMark):
        return
    try:
        _JOB_API[0].CloseHandle(job)
    except Exception:  # noqa: BLE001
        pass

# #959, Linux only: a process in a check that moved to a session or process group of its own is not reached by
# kill_tree (killpg). ccx does not end it (the maintainer chose "report only", 2026-12-11), but says it is left: the
# check's environment carries a token of its own, and after a timeout or a stop ccx reads /proc for processes that
# still carry it. Nothing here sends a signal. Any failure leaves today's behaviour (no report), never a failed check.
CHECK_TREE_VAR = "CCX_CHECK_TREE"
LEFT_SCAN_SEC = 2.0             # the most a timeout or a stop waits for that reading
LEFT_SHOWN = 10                 # pids written into the run record; the rest are counted
_PROC_SCAN = None               # "" once /proc proved readable as ours, else why not (probed once per process)
_BOOT = None                    # (boot time in Unix seconds, clock ticks per second), or () if unknown


def _linux() -> bool:
    return sys.platform.startswith("linux")


class _TreeMark:
    """What a Linux check's processes carry (`token`, in CCX_CHECK_TREE), when its root started (clock ticks after
    boot, or None if unknown: then nothing is left out by start time) and the root's process group (`pgrp`, the
    root's pid: start_new_session; the group kill_tree sends SIGKILL to). Stands where Windows has its Job Object."""

    def __init__(self):
        import secrets
        self.token, self.start, self.pgrp = secrets.token_hex(16), None, None


def _tree_job_env(job, env):
    """The environment to start a check with: a copy carrying the token when `job` is a _TreeMark, else None (start as
    asked). A token already there (ccx inside another ccx's check) is kept and this one appended after a colon, so the
    outer check's report still finds what the inner one started. The caller's mapping is never changed."""
    if not isinstance(job, _TreeMark):
        return None
    out = dict(os.environ if env is None else env)
    old = out.get(CHECK_TREE_VAR)
    out[CHECK_TREE_VAR] = f"{old}:{job.token}" if old else job.token
    return out


def _proc_self() -> tuple[str, str]:
    """(readlink /proc/self, /proc/self/status): their own function, so a test can stand in for them."""
    with open("/proc/self/status", encoding="utf-8", errors="replace") as f:
        return os.readlink("/proc/self"), f.read()


def _proc_scan_unavailable() -> str:
    """"" if this process may read /proc to find a check's leftovers, else why not. Probed once and cached: /proc must
    be this pid namespace's (/proc/self names this process, and NSpid has one value, ours: one mounted from another
    namespace would give other numbers), and the directory, dir_fd reads and our own environ must work."""
    global _PROC_SCAN
    if _PROC_SCAN is None:
        try:
            _PROC_SCAN = _probe_proc()
        except Exception as e:  # noqa: BLE001 — no report, today's behaviour
            _PROC_SCAN = f"{type(e).__name__}: {e}"
    return _PROC_SCAN


def _probe_proc() -> str:
    if not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd:
        return "no O_DIRECTORY / dir_fd here"
    me = str(os.getpid())
    link, status = _proc_self()
    if link != me:
        return f"/proc/self is {link}, not this process ({me}): /proc belongs to another pid namespace"
    ns = [line.split()[1:] for line in status.splitlines() if line.startswith("NSpid:")]
    if ns != [[me]]:
        return f"/proc/self/status NSpid is {ns[0] if ns else 'missing'}, not just {me}"
    if os.getpid() not in _proc_pids():
        return "this process is not listed in /proc"
    fd = _proc_open(os.getpid())
    try:
        _proc_read(fd, "stat")
        _proc_read(fd, "environ")
    finally:
        os.close(fd)
    return ""


def _proc_pids() -> list[int]:
    return [int(n) for n in os.listdir("/proc") if n.isdigit()]


def _proc_open(pid: int) -> int:
    """An fd for /proc/<pid> itself: reads through it stay with that one process, whatever later takes its pid."""
    return os.open(f"/proc/{int(pid)}", os.O_RDONLY | os.O_DIRECTORY)


def _proc_read(fd: int, name: str) -> bytes:
    f = os.open(name, os.O_RDONLY, dir_fd=fd)
    try:
        chunks = []
        while True:
            b = os.read(f, 65536)
            if not b:
                return b"".join(chunks)
            chunks.append(b)
    finally:
        os.close(f)


def _stat_fields(stat: bytes) -> tuple[str, int, int]:
    """(comm, pgrp, starttime) from /proc/<pid>/stat: comm is in parentheses and may hold any byte, so the fields after
    it are read from the last ")"; pgrp is field 5, starttime field 22 (clock ticks after boot)."""
    head, _, rest = stat.rpartition(b")")
    comm = head.partition(b"(")[2].decode("utf-8", "replace")[:15]
    fields = rest.split()
    return comm, int(fields[2]), int(fields[19])


def _start_of(pid: int) -> int | None:
    try:
        fd = _proc_open(pid)
        try:
            return _stat_fields(_proc_read(fd, "stat"))[2]
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 — unknown: nothing is left out by start time
        return None


def unreaped(pid: int | None) -> bool:
    """Linux: has this process already ended, only not yet been reaped by its parent (a zombie, state Z or X)? Such a
    number still answers os.kill(pid, 0), and so pid_alive, until someone waits for it: in a container whose process 1
    never does, forever. False on other platforms and whenever it cannot be read here (the same /proc check as the
    leftover scan), which keeps the old answer."""
    if not pid or not sys.platform.startswith("linux") or _proc_scan_unavailable():
        return False
    try:
        fd = _proc_open(int(pid))
        try:
            return _proc_read(fd, "stat").rpartition(b")")[2].split()[0] in (b"Z", b"X")
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 — unknown: taken for still running
        return False


def group_left(pgid: int | None) -> list[int]:
    """#1236, Linux: the processes other than `pgid` itself still running (not zombies) in process group `pgid`, what a
    sub-agent started (start_new_session made its pid its group's id) and left running when it ended. [] on other
    platforms and whenever /proc cannot be read as ours (the leftover scan's check): the old answer."""
    if sys.platform == "darwin" and pgid:
        try:
            return [x[0] for x in _mac_group(int(pgid))]
        except Exception:  # noqa: BLE001 — not readable: the old answer
            return []
    if not pgid or not _linux() or _proc_scan_unavailable():
        return []
    found = []
    for pid in _proc_pids():
        if pid == pgid:
            continue
        try:
            fd = _proc_open(pid)
            try:
                stat = _proc_read(fd, "stat")
            finally:
                os.close(fd)
            if stat.rpartition(b")")[2].split()[0] not in (b"Z", b"X") and _stat_fields(stat)[1] == int(pgid):
                found.append(pid)
        except (OSError, ValueError, IndexError):
            continue                       # gone meanwhile, or not readable: not counted
    return found


def _iso(unix_seconds: float) -> str:
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(unix_seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return ""


def _linux_one(pid: int) -> tuple[int, str, str]:
    """(pid, program name, start as UTC text) of a process, as far as /proc says; "" for what cannot be read."""
    comm, started = "", ""
    try:
        fd = _proc_open(pid)
        try:
            comm, _, ticks = _stat_fields(_proc_read(fd, "stat"))
        finally:
            os.close(fd)
        boot = _boot()
        started = _iso(boot[0] + ticks / boot[1]) if boot else ""
    except Exception:  # noqa: BLE001 — a label only
        pass
    return pid, comm, started


def _mac_lib():
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_pidinfo.restype = ctypes.c_int
    lib.proc_pidinfo.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    lib.proc_listpids.restype = ctypes.c_int
    lib.proc_listpids.argtypes = (ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int)
    return lib


def _mac_member(raw: bytes, pgid: int) -> tuple[str, str] | None:
    """(program name, start as UTC text) of the process a struct proc_bsdinfo (see _mac_start: 136 bytes) describes when
    it is in process group `pgid` and not already ended (a zombie, pbi_status 5: SZOMB); None otherwise. pbi_status is at
    4, pbi_comm (16 bytes) at 48, pbi_pgid at 100, pbi_start_tvsec at 120."""
    import struct
    if len(raw) != 136:
        return None
    status, = struct.unpack_from("=I", raw, 4)
    group, = struct.unpack_from("=I", raw, 100)
    sec, = struct.unpack_from("=Q", raw, 120)
    if status == 5 or group != pgid:
        return None
    return raw[48:64].split(b"\0")[0].decode("utf-8", "replace"), _iso(sec) if sec else ""


def _mac_group(pgid: int) -> list[tuple[int, str, str]]:
    """#1236, macOS: the processes other than `pgid` itself still running in process group `pgid`, as Linux's group_left
    finds them: libproc lists a group's members (PROC_PGRP_ONLY), each is read again and kept only when its own record
    says that group and a state other than zombie. Written without a Mac to run it on."""
    import ctypes
    lib = _mac_lib()
    buf = (ctypes.c_int * 4096)()
    lib.proc_listpids(2, int(pgid), buf, ctypes.sizeof(buf))          # 2: PROC_PGRP_ONLY
    found = []
    for pid in buf:
        if pid <= 0 or pid == pgid:
            continue
        raw = ctypes.create_string_buffer(136)
        if lib.proc_pidinfo(pid, 3, 0, raw, len(raw)) != len(raw):    # 3: PROC_PIDTBSDINFO
            continue
        import struct
        if struct.unpack_from("=I", raw.raw, 12)[0] != pid:
            continue
        one = _mac_member(raw.raw, int(pgid))
        if one:
            found.append((pid, *one))
    return found


def _win_table() -> dict[int, tuple[int, str]] | None:
    """Windows: {process number: (its parent's number, program name)} for every process, from one Toolhelp snapshot;
    None when it cannot be taken. A process keeps naming the parent that started it after that parent ended."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)     # private: windll's shared prototypes stay as they are
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k.Process32FirstW.restype = k.Process32NextW.restype = wintypes.BOOL
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    snap = k.CreateToolhelp32Snapshot(0x2, 0)               # TH32CS_SNAPPROCESS
    if snap in (None, 0, ctypes.c_void_p(-1).value):
        return None
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(Entry)
        table, ok = {}, k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            table[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = k.Process32NextW(snap, ctypes.byref(e))
        return table
    finally:
        k.CloseHandle(snap)


def _win_start_int(pid: int) -> int | None:
    s = _win_start(pid)
    return int(s[3:]) if s else None


def win_left(pid: int | None, recorded: str | None) -> list[tuple[int, str, str]]:
    """#1236, Windows: the processes still running that were started by the sub-agent `pid` (its recorded start
    `recorded`, proc_start's `nt:...`) or by what it started, after it ended itself: [(number, program name, start as UTC
    text)] oldest first. Windows has no process group to ask for, so this follows the parent each process names (it still
    names it when that parent has ended), from the sub-agent down through parents that are still running, and keeps a
    process only when it began after its parent did (a number reused by another process did not start what began
    before it). While another process holds the sub-agent's number, only what began before that process did counts.
    This is evidence, not proof: a number reused and then ended in its turn cannot be told from the sub-agent, and a
    process whose own parent has ended too is not linked to it any more: so what this finds is only named, never ended
    (recover.left_running says not sure). [] with no recorded start, on another platform and whenever it cannot be
    read: the old answer (nothing left)."""
    if not pid or not isinstance(recorded, str) or not recorded.startswith("nt:"):
        return []
    try:                                       # (off Windows the snapshot raises: left_others only asks there)
        s0 = int(recorded[3:])
        table = _win_table()
        if not table:
            return []
        holder = None
        if pid in table:
            holder = _win_start_int(pid)
            # Not readable: it left the system after the snapshot, as if it had never been in it (#1636), or something
            # holds the number and refuses. pid_alive says no to both; a new snapshot tells them apart.
            if holder is None and pid in (_win_table() or {pid: None}):
                return []                      # nothing to compare with
            if holder == s0 and pid_alive(pid):
                return []                      # the sub-agent itself is still there: nothing was left
            holder = None if holder == s0 else holder
        mine, x = set(), os.getpid()           # this process, its ancestors and what it started: never counted
        while x and x not in mine:
            mine.add(x)
            x = table.get(x, (0, ""))[0]
        mine_below, grow = {os.getpid()}, True
        while grow:
            grow = False
            for p, (parent, _) in table.items():
                if parent in mine_below and p not in mine_below:
                    mine_below.add(p)
                    grow = True
        mine |= mine_below
        found, todo = {}, [(pid, s0)]
        while todo:
            parent, began = todo.pop()
            for p, (up, name) in table.items():
                if up != parent or p in found or p in mine or p == pid or not pid_alive(p):
                    continue
                at = _win_start_int(p)
                if at is None or at < began or (parent == pid and holder is not None and at >= holder):
                    continue
                found[p] = (at, name)
                todo.append((p, at))
        return [(p, name, _iso((at - 116444736000000000) / 1e7)) for p, (at, name) in
                sorted(found.items(), key=lambda kv: (kv[1][0], kv[0]))]
    except Exception:  # noqa: BLE001 — not readable: nothing is judged
        return []


def left_others(pid: int | None, recorded: str | None) -> list[tuple[int, str, str]]:
    """#1236: what a sub-agent that ended itself left running, (number, program name, start as UTC text) each: on Linux and
    macOS the other members of the process group its number names (group_left), on Windows the processes that began
    under it (win_left). [] when there are none or they cannot be looked for here."""
    if os.name == "nt":
        return win_left(pid, recorded)
    if sys.platform == "darwin":
        try:
            return _mac_group(int(pid)) if pid else []
        except Exception:  # noqa: BLE001
            return []
    return [_linux_one(p) for p in group_left(pid)]


def _carries(environ: bytes, token: str) -> bool:
    """Does this environ (NUL-separated, as /proc gives it) hold `token` as one whole item of CCX_CHECK_TREE?"""
    key = CHECK_TREE_VAR.encode() + b"="
    return any(token in item[len(key):].decode("ascii", "replace").split(":")
               for item in environ.split(b"\0") if item.startswith(key))


def _left_one(pid: int, job) -> tuple[int, int, str] | None:
    """(pid, starttime, comm) if this process carries the check's token, did not start before its root and is not in
    the root's process group; None if not, or if it cannot be read (another user's, not dumpable, gone). That group
    was just sent SIGKILL: a member still in /proc is on its way out, not left running."""
    try:
        fd = _proc_open(pid)
    except OSError:
        return None
    try:
        comm, pgrp, start = _stat_fields(_proc_read(fd, "stat"))
        if job.start is not None and start < job.start:      # older than the check: not started by it
            return None
        if job.pgrp is not None and pgrp == job.pgrp:        # in the group the kill reached
            return None
        return (pid, start, comm) if _carries(_proc_read(fd, "environ"), job.token) else None
    except (OSError, ValueError, IndexError):
        return None
    finally:
        os.close(fd)


def _tree_left(job, wait: float = LEFT_SCAN_SEC) -> tuple[list[tuple[int, int, str]], str]:
    """(the processes still carrying the check's token, "" when every process was looked at, else why not). Read by a
    daemon thread, at most `wait` seconds: reading a process's environ can block while it is stuck (uninterruptible
    sleep), and a daemon thread never keeps ccx from exiting. What the thread finds after the wait is dropped."""
    import threading
    found, lock, state = [], threading.Lock(), {"done": False, "late": False, "error": ""}
    me = os.getpid()

    def scan():
        try:
            for pid in _proc_pids():
                hit = None if pid == me else _left_one(pid, job)
                if hit:
                    with lock:
                        if state["late"]:
                            return
                        found.append(hit)
            with lock:
                state["done"] = True
        except Exception as e:  # noqa: BLE001 — not done: reported as an unfinished look, with the error's type
            with lock:
                state["error"] = type(e).__name__

    t = threading.Thread(target=scan, daemon=True, name="ccx-check-scan")
    try:
        t.start()
    except RuntimeError:                       # "can't start new thread"
        return [], "could not start (no thread: RuntimeError)"
    t.join(wait)
    with lock:
        state["late"] = True
        why = ("" if state["done"] else f"stopped on an error ({state['error']})" if state["error"]
               else f"did not finish within {wait:g}s")
        return list(found), why


def _boot() -> tuple:
    global _BOOT
    if _BOOT is None:
        try:
            with open("/proc/stat", encoding="ascii", errors="replace") as f:
                btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
            _BOOT = (btime, os.sysconf("SC_CLK_TCK"))
        except Exception:  # noqa: BLE001 — start times are then left out
            _BOOT = ()
    return _BOOT


def _tree_job_left(job, how: str) -> tuple[tuple[int, bool] | None, str]:
    """After a timeout or a stop (`how`): ((how many processes the check started are still running, whether ccx could
    look at all of them), the run record's text naming them) on Linux; (None, "") elsewhere; (None, why) when it failed
    (the tail is then as before)."""
    if not isinstance(job, _TreeMark):
        return None, ""
    try:
        left, unfinished = _tree_left(job)
        left.sort(key=lambda x: (x[1], x[0]))
        parts = []
        if left:
            boot = _boot()
            from datetime import datetime, timezone

            def started(ticks: int) -> str:
                if not boot:
                    return ""
                at = datetime.fromtimestamp(boot[0] + ticks / boot[1], timezone.utc)
                return f" started {at.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            shown = ", ".join(f"pid {pid}{started(start)} comm={comm}" for pid, start, comm in left[:LEFT_SHOWN])
            more = f" (+{len(left) - LEFT_SHOWN} more)" if len(left) > LEFT_SHOWN else ""
            parts.append(f"still running after the {how}, not ended by ccx (may include processes this check did "
                         f"not start, and a pid may have been reused since: check the start time and name before "
                         f"ending any): {shown}{more}")
        if unfinished:
            parts.append(f"the look for processes it started that are still running {unfinished}")
        return (len(left), not unfinished), "; ".join(parts)
    except Exception as e:  # noqa: BLE001 — no count, so the tail is today's; the record says what went wrong
        return None, f"the look for processes it started that are still running failed ({type(e).__name__})"


def pid_alive(pid: int | None) -> bool:
    """Is this process still running? (Windows: os.kill(pid, 0) would terminate it, so ask the kernel instead.)"""
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _win_start(pid: int) -> str | None:
    """Windows: the process's creation time (a FILETIME, fixed when it started: a changed clock does not move it)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)     # private: windll's shared prototypes stay as they are
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetProcessTimes.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, int(pid))              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return f"nt:{(t[0].dwHighDateTime << 32) | t[0].dwLowDateTime}"
    finally:
        k.CloseHandle(h)


def win_starts() -> dict[int, str]:
    """Windows: {process number: its start, as proc_start gives it} for every process, also those this account may not
    open, from one NtQuerySystemInformation list (kind 5). {} elsewhere and when it cannot be read."""
    if os.name != "nt":
        return {}
    try:
        import ctypes
        import struct
        ask = ctypes.WinDLL("ntdll").NtQuerySystemInformation
        ask.argtypes = (ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong))
        size, need = 1 << 20, ctypes.c_ulong()
        for _ in range(8):
            buf = ctypes.create_string_buffer(size)
            status = ask(5, buf, size, ctypes.byref(need)) & 0xffffffff
            if status != 0xc0000004:                        # STATUS_INFO_LENGTH_MISMATCH: more processes than room
                break
            size = max(size * 2, need.value + 65536)
        if status:
            return {}
        # each entry: how far the next one is at 0, CreateTime at 32, UniqueProcessId at 80 (68 in a 32-bit Python)
        number, out, at = (("=Q", 80) if ctypes.sizeof(ctypes.c_void_p) == 8 else ("=I", 68)), {}, 0
        while True:
            began, = struct.unpack_from("=Q", buf, at + 32)
            if began:
                out[struct.unpack_from(number[0], buf, at + number[1])[0]] = f"nt:{began}"
            step, = struct.unpack_from("=I", buf, at)
            if not step:
                return out
            at += step
    except Exception:  # noqa: BLE001 — not known, as in proc_start
        return {}


def _linux_start(pid: int) -> str | None:
    """Linux: `linux:<boot id>:<pid namespace>:<time namespace>:<start ticks>`. The start is in clock ticks after
    boot, not converted to wall-clock time (that moves when the clock is set); the boot id tells a reboot; the pid
    namespace says whose pid numbers these are (another container's process 5 is not ours); the time namespace
    (`-` when it cannot be read) because starttime is shifted by it. Nothing is read unless /proc is this process's own
    pid namespace's (the check the leftover scan makes: /proc/self is us, NSpid has one level): a /proc mounted from
    another namespace answers about other processes. That check also wants our own `environ` and `stat` readable (it
    was made for the leftover scan, #959): when it fails, no identity can be taken at all, and the old behaviour (judge
    by the number) stays, the safe direction."""
    if _proc_scan_unavailable():
        return None
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
        boot = f.read().strip()
    ns = os.readlink("/proc/self/ns/pid").partition("[")[2].rstrip("]")      # "pid:[4026531836]" -> the number
    try:
        tns = os.readlink("/proc/self/ns/time").partition("[")[2].rstrip("]") or "-"
    except OSError:
        tns = "-"                                                           # Linux before 5.6: no time namespaces
    ticks = _start_of(pid)
    if not boot or not ns or ticks is None:
        return None
    return f"linux:{boot}:{ns}:{tns}:{ticks}"


def _mac_start(pid: int) -> str | None:
    """macOS: `mac:<seconds>.<microseconds>`, when the process started (#1273). The kernel wrote it down then, so a
    clock changed later does not move it. From libproc's proc_pidinfo, so no `ps` is started and no date text is read.
    None for a process of another user, an ended one nobody has reaped, and an answer that is not the whole record
    (struct proc_bsdinfo in <sys/proc_info.h>: 136 bytes, pbi_pid at 12, pbi_start_tvsec and _tvusec at 120)."""
    import ctypes
    import struct
    info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    info.restype = ctypes.c_int
    info.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    buf = ctypes.create_string_buffer(136)
    if info(pid, 3, 0, buf, len(buf)) != len(buf):           # 3: PROC_PIDTBSDINFO
        return None
    sec, usec = struct.unpack_from("=QQ", buf.raw, 120)
    if struct.unpack_from("=I", buf.raw, 12)[0] != pid or not sec or usec >= 1_000_000:
        return None
    return f"mac:{sec}.{usec:06d}"


def proc_start(pid: int | None) -> str | None:
    """Who this process number is right now, as a short string, or None when that cannot be read (no such process,
    no permission, a platform without a reader). The same process gives the same string for as
    long as it lives; a process that took the number later gives another one. Run records keep it (`ccx_start`,
    `pid_start`) so that a reused number can be told from the original (#1045)."""
    if not pid:
        return None
    try:
        if os.name == "nt":
            return _win_start(int(pid))
        if sys.platform.startswith("linux"):
            return _linux_start(int(pid))
        if sys.platform == "darwin":
            return _mac_start(int(pid))
    except Exception:  # noqa: BLE001 — unknown, and unknown always means "still the same"
        return None
    return None


def clock_base() -> float:
    """The time of day this machine started at, by its clock now: less than earlier when the clock was set back since.
    Windows: always from the tick count, because time.monotonic reads another counter from Python 3.13 on."""
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetTickCount64.restype = ctypes.c_ulonglong
            return round(time.time() - k.GetTickCount64() / 1000, 3)
        except Exception:  # noqa: BLE001 — read while this module loads: no ccx command may fail on it
            pass
    return round(time.time() - time.monotonic(), 3)


CLOCK_BASE_AT_START = clock_base()          # of this process: its own start is compared with others' too (ccx.nested)


def same_process(pid: int | None, recorded: str | None) -> bool:
    """False only when it is proven that `pid` is not the process `recorded` (a proc_start string) was taken from: both
    can be read, are from the same kind of reader, and differ. Anything else (nothing recorded, an old record, not
    readable here, another platform or pid namespace) is True: a run is better taken for still there than closed under
    its own feet."""
    if not recorded or not pid:
        return True
    now = proc_start(pid)
    if not now:
        return True
    old, new = str(recorded).split(":"), now.split(":")
    if old[0] != new[0]:
        return True
    if old[0] in ("nt", "mac"):
        return recorded == now
    if old[0] == "linux" and len(old) == 5 and len(new) == 5:
        # (boot, pid ns, time ns, ticks); any other length (a draft 4-part format that was never released) is unknown
        o_boot, o_ns, o_tns, o_ticks = old[1], old[2], old[3], old[4]
        if o_boot != new[1]:
            # another boot: nothing from before it is running. ccx_alive only asks for records of this host name; two
            # machines sharing one host name (a shared hub) are not told apart by that, and this answer is then wrong
            # for a number that is free on the other machine. Known remainder: the code before this change judged
            # such a record gone as well, whenever the number was free here.
            return False
        if o_ns != new[2] or o_tns != new[3]:
            return True               # another pid or time namespace (or one unreadable on one side): cannot tell
        return o_ticks == new[4]
    return True


def ccx_alive(rec: dict) -> bool:
    """Is the ccx process that owns this run record still there? Its number is alive and, where the record kept its
    start (`ccx_start`), the process holding it is the one that started the run. A number reused by an unrelated
    process says no (#1045)."""
    pid = rec.get("ccx_pid")
    if not pid_alive(pid):
        return False
    # another machine's record (a shared hub): its start says nothing about the process here that has the same number
    if pid == os.getpid() or rec.get("host") != socket.gethostname():
        return True
    return same_process(pid, rec.get("ccx_start"))


def wall_now() -> str:
    """The wall-clock moment, UTC ISO 8601 with milliseconds (a timestamp to read back, never to subtract: durations
    come from a monotonic clock, time.perf_counter, which wall-clock changes cannot move on Windows or POSIX)."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def execute(agent: str, inv: Invocation, timeout: int, env: dict, on_session=None, watch=None,
            watch_every: float = 20.0, on_start=None, stop_file: Path | None = None,
            stall_sec: float = 0, on_line=None) -> tuple[Outcome, str, str]:
    """Run the sub-agent, streaming stdout so the session id is persisted the moment it appears. `watch()` is
    asked every `watch_every` seconds while it runs; a reason it returns stops the run (e.g. a spending cap): a text,
    or (kind, text) for another kind than over_budget.
    `on_line(line)` gets each stdout line as it arrives.
    `on_start(pid)` gets the child's pid at once; `stop_file` appearing (`ccx stop`) stops the run the same way.
    `stall_sec` > 0 (experimental, run.stall_minutes): no stdout line for that long stops the tree too, as a
    timeout marked `stalled`; 0 leaves the run exactly as before. A `stop_file` that already exists starts no
    process: the outcome is user_stopped at once (#1046)."""
    import threading
    import time
    if stop_file and stop_file.exists():
        # #1046: a `ccx stop` that landed while the run was getting ready: the sub-agent is not started at all
        return Outcome(ok=False, error="stopped by `ccx stop`", kind="user_stopped"), "", ""
    if inv.last_message_file:
        # an earlier attempt of this run wrote its answer there: a program that ends without one must not hand that in as
        # its own (it was then refused as another dispatch's receipt, and the run stopped there)
        try:
            inv.last_message_file.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        from .semantic_cli import launch_argv
        if inv.receipt:
            from .prompts import bind_receipt
            bind_receipt(inv, inv.receipt)
        argv = launch_argv(inv.argv)     # #713: a .cmd shim never gets an argument cmd.exe would re-interpret
    except ValueError as e:
        return Outcome(ok=False, error=f"could not start {agent} (ccx launch refused): {e}", kind="error"), "", ""
    try:
        # bytes, decoded line by line with decode_output (#335): a text-mode pipe with errors="replace" turned any
        # non-UTF-8 byte into U+FFFD for good
        proc = subprocess.Popen(argv, cwd=str(inv.cwd), env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_flags())
    except OSError as e:
        oc = Outcome(ok=False, error=f"could not start {agent} (ccx launch failed): {e}", kind="error")
        return oc, "", ""
    started_at, t_launch = wall_now(), time.perf_counter()       # #392: launch moment
    first_event: list = []                                         # [(wall, monotonic)] of the first stdout line
    if on_start:
        try:
            on_start(proc.pid)
        except Exception:  # noqa: BLE001 — bookkeeping must never kill the run
            pass
    err_chunks: list[str] = []
    t_err = threading.Thread(target=lambda: err_chunks.extend(decode_output(raw) for raw in proc.stderr),
                             daemon=True)
    t_err.start()
    try:
        # UTF-8 with the platform's line ending, as the former text-mode pipe wrote it
        proc.stdin.write(inv.stdin.replace("\n", os.linesep).encode("utf-8"))
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    out_lines: list[str] = []
    seen = False
    fired: list[bool] = []

    def _stop():
        if not kill_tree(proc.pid):       # the whole tree: a .cmd shim's child would otherwise run on
            proc.kill()

    def _kill():
        fired.append(True)
        _stop()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    stopped: list[tuple[str, str]] = []      # (kind, why)
    done_ev = threading.Event()

    def _watch():
        import time
        nxt = time.monotonic() + watch_every
        while not done_ev.wait(min(1.0, watch_every) if stop_file else watch_every):
            if stop_file and stop_file.exists():
                stopped.append(("user_stopped", "stopped by `ccx stop`"))
                _stop()
                return
            if not watch or time.monotonic() < nxt:
                continue
            nxt = time.monotonic() + watch_every
            try:
                why = watch()
            except Exception:  # noqa: BLE001 — a failing check never stops the run
                why = None
            if why:
                stopped.append(why if isinstance(why, tuple) else ("over_budget", why))
                _stop()
                return
    if watch or stop_file:
        threading.Thread(target=_watch, daemon=True).start()
    last_event = [time.monotonic()]          # the last stdout line (each is one event of the CLI's JSON stream)

    def _stall():
        while not done_ev.wait(min(1.0, stall_sec / 4)):
            quiet = time.monotonic() - last_event[0]
            if quiet >= stall_sec and not fired and not stopped and not (stop_file and stop_file.exists()):
                stopped.append(("stalled", f"stalled: no event from {agent} for {quiet:.0f}s "
                                           f"(run.stall_minutes = {stall_sec / 60:g})"))
                _stop()
                return
    if stall_sec and stall_sec > 0:
        threading.Thread(target=_stall, daemon=True).start()
    rc = -1
    try:
        for raw in proc.stdout:
            last_event[0] = time.monotonic()
            if not first_event:
                first_event.append((wall_now(), time.perf_counter()))
            line = decode_output(raw)
            out_lines.append(line)
            if on_line:
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001 — showing the output must never kill the run
                    pass
            if not seen and on_session:
                sid = _first_session_id(agent, line.strip())
                if sid:
                    seen = True
                    try:
                        on_session(sid)
                    except Exception:  # noqa: BLE001 — bookkeeping must never kill the run
                        pass
        rc = proc.wait()
    except BaseException:
        _stop()                 # Ctrl+C or a crash in ccx: its own process group no longer gets the signal
        raise
    finally:
        timer.cancel()
        done_ev.set()
    timed_out = bool(fired)
    t_err.join(timeout=5)
    so, se = "".join(out_lines), "".join(err_chunks)
    oc = PARSERS[agent](so, se, rc, inv.last_message_file)
    if inv.receipt and oc.result is not None:
        # Missing IDs stay missing. A receipt is never populated from the outgoing prompt.
        reported = oc.result if isinstance(oc.result, dict) else {}
        oc.receipt = {key: reported.get(key) for key in inv.receipt}
    oc.started_at, oc.exit_code = started_at, rc
    if first_event:
        oc.first_event_at = first_event[0][0]
        oc.startup_seconds = round(max(0.0, first_event[0][1] - t_launch), 3)
    if timed_out and not oc.ok:
        oc.error, oc.kind = f"timed out after {timeout}s", "timeout"
    if not stopped and stop_file and stop_file.exists() and not oc.ok:
        stopped.append(("user_stopped", "stopped by `ccx stop`"))   # `ccx stop` killed the tree itself
    if stopped and not (stopped[0][0] in ("user_stopped", "stalled", "max_usd") and oc.ok):
        # a stop that came as the sub-agent finished keeps its finished result: nothing done is thrown away
        oc.ok, oc.kind, oc.error = False, *stopped[0]
        if oc.kind == "stalled":
            # kept as a timeout: every rule for a timeout (no climb, resumable, not learned as the model's
            # failure, ccx resume / ui / lanes / merge) applies unchanged; `stalled` says which kind of timeout
            oc.kind, oc.stalled = "timeout", True
    if oc.kind == "quota" and not oc.retry_after and quota_hint(oc.error or ""):
        # whatever the agent, but only from an error that is itself the quota one: a later error may name another time
        from .quota_signals import parse_reset_time
        oc.retry_after = parse_reset_time(oc.error)
    return oc, so, se


# per-agent builders and parsers, from the adapters (imported last: they use the shared pieces above)
from .agents import all_adapters as _adapters  # noqa: E402
from .agents.claude import claude_invocation, parse_claude  # noqa: E402,F401
from .agents.codex import CODEX_KEEP, _codex_kept_settings, codex_invocation, parse_codex  # noqa: E402,F401
from .agents.gemini import GEMINI_P, gemini_invocation, parse_gemini  # noqa: E402,F401

BUILDERS = {a.name: a.build for a in _adapters()}
PARSERS = {a.name: a.parse for a in _adapters()}
TESTED_VERSIONS = {a.name: a.tested_version for a in _adapters()}
