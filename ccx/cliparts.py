"""What the adapters of the agent CLIs share: how a call is described (`Invocation`) and what came back (`Outcome`), telling
a quota, login or model error from another one by its words, reading JSON out of an answer, one count of tokens, and
asking a program something without a model. It names no tool; ccx/runners.py starts the programs."""
from __future__ import annotations

import json
import locale
import re
import subprocess
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from .config import loads_deep_safe
from .osproc import group_flags, kill_tree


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


# A filtered event stream must still identify refused reads, failed launches and a full disk.
DENIED_TEXT = ("access is denied", "permission denied", "operation not permitted", "unauthorizedaccessexception",
               "拒绝访问")
LAUNCH_MARKERS = ("shellexecuteexw", "createprocesswithlogonw", "orchestrator_helper_launch",
                  "failed to launch setup helper")
DISK_FULL = ("no space left on device", "disk quota exceeded", "disc quota exceeded",      # ENOSPC, EDQUOT (macOS: Disc)
             "[winerror 112]", "not enough space on the disk")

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


# How the error message of a CLI begins when its service refused the login (Claude Code, Codex and agy, as the fakes have them)
_LOGIN_REFUSED = re.compile(
    r"\s*(?:error:\s*)?(?:failed to authenticate\b|not logged in\b|authentication required\b|invalid api key\b|"
    r"(?:your )?(?:oauth |access )?token (?:has |is )?expired\b|(?:api error:\s*|unexpected status\s*|"
    r"exceeded retry limit, last status:\s*)?401\b)", re.I)


def login_refused(message: str) -> bool:
    """Does the CLI's own error message say that it is logged out? For a message from its protocol or its final answer, not
    for its log: a word about logins there may come from the files it works on. Then a job may move to another agent."""
    return bool(_LOGIN_REFUSED.match(message or ""))


@dataclass
class Invocation:
    argv: list[str]
    stdin: str
    cwd: Path
    last_message_file: Path | None = None
    spill_dir: Path | None = None        # where a long --settings JSON goes as a file (#585); None = always inline
    settings_file: Path | None = None    # the file ccx wrote for `--settings` (the credential guard may rewrite it)
    receipt: dict | None = None          # task and dispatch IDs of this launch, for delegate.run
    mcp_off: list[str] | None = None     # MCP servers of the user's own settings this launch turned off (the receipt names them)


def left_rows(left) -> list[dict]:
    """The same as `left_of` gives it, for an attempt's `left_running` in the record."""
    return [{"pid": n, "name": name, "started": at} for n, name, at in left]


def left_of(attempts: list[dict]) -> list[tuple[int, str, str]]:
    """What these attempts started that still ran after they had ended: a stop did not reach it (`Outcome.left_running`), or
    another agent went on meanwhile (takeover_run.note_left). Each once; what has another shape is passed over."""
    rows = [x for a in attempts if isinstance(a.get("left_running"), list) for x in a["left_running"] if isinstance(x, dict)]
    return list({(x["pid"], x["started"]): (x["pid"], x["name"], x["started"]) for x in rows
                 if type(x.get("pid")) is int and isinstance(x.get("name"), str) and isinstance(x.get("started"), str)}.values())


@dataclass
class Outcome:
    ok: bool
    session_id: str | None = None
    result: dict | None = None
    raw_text: str = ""
    usage: dict = field(default_factory=dict)
    cost_usd: float | None = None
    error: str | None = None
    auth_problem: bool = False  # a word about logins is in what it printed: a hint for the person
    login_refused: bool = False         # set by `logged_out`: the CLI itself said that its login was refused, for sure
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
    usage_short: bool = False    # a part of `usage` is missing: it came under a name or in a form this ccx does not know (`counts`)
    usage_unsaid: bool = False   # it worked and never said what it used: its cost is unknown, however it ended
    exit_code: int | None = None        # what the program ended with; None: it never started (in the record of a
                                        # failed attempt)
    slept_s: int = 0             # how long the computer slept meanwhile (ccx/awake.py): not in its time limit
    tree_job: str = ""          # why a stop may have missed a program it started (Windows: runners._AgentJob); "" = none
    left_running: list = field(default_factory=list)    # not Windows: what it started that a stop did not reach (runners.still_at_work)
    was_under: dict = field(default_factory=dict)       # never written: all that ran under it when it was stopped (runners.look_under)

    def logged_out(self) -> None:
        """The CLI's own error is a refused login (`login_refused` above). That is what this run ended with, whatever else is
        in its log; the error's JSON body is no answer."""
        self.ok, self.kind, self.auth_problem, self.login_refused, self.result = False, "auth", True, True, None

    def how_it_went(self) -> dict:
        """Of the program itself, for the attempt's row in the record; only what there is to say."""
        r = self.result if isinstance(self.result, dict) else {}
        return {**({"stalled": True} if self.stalled else {}),
                **({"said": {"status": r["status"], "summary": str(r.get("summary") or "")[:4000]}}
                   if r.get("status") in ("blocked", "failed") else {}),
                **({"tree_job": self.tree_job} if self.tree_job else {}),       # #1885
                **({"left_running": left_rows(self.left_running)} if self.left_running else {}),
                **({"slept": self.slept_s} if self.slept_s else {}),            # part of `seconds`, not of the time limit
                **({"exit_code": self.exit_code} if not self.ok else {}),
                # #392: CLI launch and first event (wall clock), the gap between them (monotonic); absent: never started
                **({"started_at": self.started_at, "first_event_at": self.first_event_at,
                    "startup_seconds": self.startup_seconds} if self.started_at else {})}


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


CANNOT_READ = "ccx cannot read what this CLI printed"        # kind `env` (envfail): no other model would do better


def read_back(parse, stdout: str, stderr: str, rc: int, last_file=None, session: str | None = None) -> Outcome:
    """What `parse` (Adapter.parse) makes of it. A release that says something in another form than this ccx knows ends the
    attempt with that error, like any other failed one: ccx itself goes on and writes its receipt. `session`: what is known
    of it already, to read back what it used and to go on in it."""
    try:
        out = parse(stdout, stderr, rc, last_file)
        out.session_id = out.session_id if isinstance(out.session_id, (str, type(None))) else session
        return out
    except (AttributeError, TypeError, ValueError, KeyError, IndexError) as e:
        at = traceback.extract_tb(e.__traceback__)[-1]
        return Outcome(ok=False, kind="error", session_id=session, usage_short=True, error=f"{CANNOT_READ} ({Path(at.filename).name}:{at.lineno}, "
                       f"{type(e).__name__}: {str(e)[:200]}): is it newer than this ccx knows?")


_NO_COUNT = {"reasoning", "thinking", "thought", "thoughts", "cost", "usd", "duration", "ms", "tool", "tools", "calls", "turns",
             "requests", "searches", "window", "max"}


def _no_count(name: object) -> bool:
    """A number of another kind (a price, a time, how many tool calls), or one that is in the others already."""
    words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", str(name))}
    return bool(words & _NO_COUNT) or words in ({"total"}, {"total", "tokens"})


def _number(v: object) -> float | None:
    """`v` as a number of tokens; None for what is none."""
    v = int(v) if isinstance(v, str) and v.isascii() and v.isdigit() else v
    return v if type(v) in (int, float) and 0 <= v < float("inf") else None


def counts(usage: object, *names: str, may_lack: str = "") -> tuple[list[int], bool]:
    """(the count under each of `names` in what a CLI says it used, whether they are all there is). A new release may give
    a count another name: one of `names` is then not there and an unknown name has a number. What it counts is not
    guessed: the sum is too low, and whoever shows it has to say so (`Outcome.usage_short`). A name that is just not
    there is 0, and one more kind of number beside all the known ones changes nothing. `may_lack`: the one this CLI
    often leaves out, so that a new kind of number does not look like its new name."""
    if not isinstance(usage, dict):
        return [0] * len(names), not usage
    found = [usage.get(name) for name in names]
    out = [int(_number(v) or 0) for v in found]
    whole = all(v is None or _number(v) == n for v, n in zip(found, out))
    if any(v is None for name, v in zip(names, found) if name != may_lack):
        parts = [usage, *(v for k, v in usage.items() if k not in names and isinstance(v, dict) and not _no_count(k))]
        whole = whole and not any(_number(v) and k not in names and not _no_count(k) for part in parts for k, v in part.items())
    return out, whole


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
