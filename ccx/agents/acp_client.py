"""One task over ACP (Agent Client Protocol, https://agentclientprotocol.com, v1): the small program ccx starts between
itself and an agent CLI that speaks it (`agy acp`, ...). Standard library only; nothing here is about one vendor.

    python -I acp_client.py [--session ID] [--model M] [--effort E] [--mode A [--mode B]] [--quota NAME]
                            [--module NAME] [--usage-log JSON] [--setting NAME=VALUE ...]
                            [--repo-top DIR --repo-file NAME ... --repo-own FILE ...]
                            -- <agent argv...>

stdin: the task as text, then end of file. stdout: one JSON object per line, for ccx/agents/acp.py to read:
{"type": "acp.start"|"acp.session"|"acp.text"|"acp.tool"|"acp.denied"|"acp.usage"|"acp.alive"|"acp.result", ...}.
The last one is acp.result (of two the later one counts); a stream without it means this program or the agent died, and is never a finished run.

Why a process of its own and not a loop inside runners.execute: ccx writes a sub-agent's stdin once, reads its lines and
kills its process tree on a timeout, a spend cap or `ccx stop`. ACP needs a conversation in between. As a child it gets
all of that as every other CLI does, and nothing above ccx/agents knows which way an agent is driven.

Permissions: a `session/request_permission` is NEVER answered with an option that allows. What a run may do without
asking is what ccx's [permissions.<agent>] set before the task was sent (the mode, the sandbox); whatever the agent
still has to ask for was not covered by it, so the answer is "reject once" (or "cancelled" when there is no such
option) and an acp.denied line says what was refused. No file or terminal access is offered to the agent (client
capabilities are empty) and every other request is answered "method not found".

A real `agy acp` 1.6.2 ends its turn as soon as one request is refused, without a final message (checked 2026-12-22 with a
model stand-in, no account). So a turn that ended that way without a JSON answer is followed by one short message
(FOLLOW_UPS at most) that says what was refused and asks to finish without it.

Out of quota it can go on retrying without a word for minutes. With --quota NAME (a ccx agent whose program tells its own
quota, no model asked: Adapter.ask_quota) a silent run asks for it, and ends as "quota" only when the answer says the
model's quota is used up, twice, SILENT_S apart, with nothing heard since and no tool running. Silence alone, an answer
that cannot be read or quota that is left never ends a run: while there is some, a model may think for as long as it
likes. An agent that says while it retries that the service refused (Qwen Code does) needs no question: see
Client.notice."""
from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote

PROTOCOL = 1
HANDSHAKE_S = 90.0           # each answer before the task is sent; the task itself is timed by ccx (run timeout, stall)
FOLLOW_UPS = 2
ONLY_LOOKS = ("read", "search", "fetch", "think", "switch_mode")      # kinds of tool calls that change no file
PATH_KEY = re.compile(r"(?!.*(text|content))(.*(path|file|uri|dest|target))", re.IGNORECASE)      # `file_text` is what goes in
PATCHED = re.compile(r"^(?:\*\*\* (?:Add|Update|Delete) File: |\*\*\* Move to: |(?:---|\+\+\+) (?:[ab]/)?|(?:rename|copy) to )([^\s][^\t\n]*)",
                     re.MULTILINE)
EXIT_GRACE_S = 5.0
ALIVE_EVERY_S = 5.0
SILENT_S = 60.0              # nothing heard for this long: ask whether the quota is used up; then at twice the time, ...
POLL_S, DRAIN_S = 0.5, 1.0   # how often to look whether the agent is still there; how long its last words may take
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
APPROVE_ALL = ("--dangerously-skip-permissions", "--yolo", "--approve-all", "--allow-all")   # never through ccx
AUTH_REQUIRED = -32000
RATE_LIMIT_S = 90.0          # a 429 that is about speed passes within a minute or so: so long it may go on trying
SPENT = re.compile(r"quota|balance|insufficient|billing|credit|payment|arrear", re.IGNORECASE)
SPEED = re.compile(r"per[ -]?(second|minute)|/ ?min\b|rate.?limit|too many requests|\b[rt]pm\b|(try|retry).{0,20}\b(in|after)\b|"
                   r"slow down|concurren|allocated quota", re.IGNORECASE)      # the last: Alibaba's words for tokens a minute
# keys by their looks (ccx/transcript.py has the longer list, for whole conversations; this file runs without ccx)
# where one starts: not inside a word, but also right after a line's end written as \n (JSON) and after a colour code
KEY_LIKE = re.compile(r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=\\u[0-9a-fA-F]{4})|(?<=\[[mK])|(?<=\dm))(?:(?:sk|xai|gsk)[-_](?=[\w-]{0,300}\d)[\w-]{16,}|"
                      r"[prs]k_(?:live|test)_\w{10,}|AIza[\w-]{30,}|gh[opusr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|"
                      r"AKIA[0-9A-Z]{16}\b|eyJ[\w-]{8,2000}\.[\w-]{8,}\.[\w-]*)|(?<=[Bb]earer )[\w.~+/=-]{16,}")
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS)$", re.IGNORECASE)
LINE_ENDS = "\x85\u2028\u2029"          # what JSON leaves as it is and str.splitlines takes for a line's end
FOLLOW_UP = ("ccx (the program running you) did not allow: {what}. Nobody can approve a request or answer a question "
             "during this run, and it stays refused: do not try to reach the same thing another way. Do what is left of "
             "the task without it. Then finish with only the JSON result object asked for above, and name what you could "
             "not do under open_questions.")


SECRETS: list[str] = []      # own_secrets(), filled by main


class Failed(Exception):
    """The run cannot go on. `kind`: error | auth | model (this account cannot use the model that was asked for) |
    refused | quota (`resets_at`, epoch seconds, when known) | rpc (the agent's own error answer, in its words) |
    gone (it ended by itself, stderr may say why); acp.py reads what the last two are about."""

    def __init__(self, text: str, kind: str = "error", resets_at: float | None = None):
        super().__init__(text)
        self.kind, self.resets_at = kind, resets_at


def own_secrets() -> list[str]:
    """The values of the keys this run was given, longest first: some services repeat the key in an error message, and what
    is written here and on stderr is kept in ccx's records. A long part of one that holds spaces or line ends counts too:
    what is passed on comes a line at a time. Not a plain word (POSTGRES_PASSWORD=postgres) and not the place of a key
    file: those would be cut out of ordinary answers."""
    out = set()
    for v in (v for k, v in os.environ.items() if SECRET_NAME.search(k)):
        whole = v.strip()
        if len(whole) >= 8 and not (len(whole) < 16 and whole.isalpha() and (whole.islower() or whole.isupper())) \
                and not (re.match(r"[~/\\]|[A-Za-z]:[\\/]", whole) and os.path.exists(os.path.expanduser(whole))):
            out |= {whole, json.dumps(whole)[1:-1]}
            out |= {p for p in re.split(r"\s+|\\n", whole) if len(p) >= 16 and re.search(r"\d|[a-z][A-Z]", p)
                    and not re.match(r'"\w+":$|[^@]*://[^@]*$', p)}       # a JSON name, an address without a login
    return sorted(out, key=len, reverse=True)


def hidden(v):
    """Text (also inside lists and dicts) without a key: those this run was given, and whatever looks like one, because a
    program that signed in by itself keeps its key where ccx does not look."""
    if isinstance(v, str):
        for key in SECRETS:
            v = v.replace(key, "[key]")
        return KEY_LIKE.sub("[key]", v)
    if isinstance(v, dict):
        return {k: hidden(x) for k, x in v.items()}
    return [hidden(x) for x in v] if isinstance(v, list) else v


def emit(event: str, **fields) -> None:
    line = json.dumps({"type": f"acp.{event}", **hidden(fields)}, ensure_ascii=False)
    for c in LINE_ENDS:                   # str.splitlines (acp.py, the logs' readers) would cut the line there
        line = line.replace(c, f"\\u{ord(c):04x}")
    # a lone surrogate from the agent must not end the run
    sys.stdout.buffer.write(line.encode("utf-8", "replace") + b"\n")
    sys.stdout.buffer.flush()


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _short(v, n: int = 300) -> str:
    text = hidden(" ".join(hidden(str(v or "")).split()))       # before the cut: half a key is not recognised any more
    return text if len(text) <= n else text[:n] + "..."


def has_json_object(text: str) -> bool:
    a, b = text.find("{"), text.rfind("}")
    if a == -1 or b <= a:
        return False
    try:
        return isinstance(json.loads(text[a:b + 1]), dict)
    except (ValueError, RecursionError):
        return False


def paths_in(given, key: str = "", deep: int = 0) -> list[str]:
    """The files the input of a tool call names, whatever that tool calls them; also in the head lines of a patch."""
    if isinstance(given, str):
        if PATH_KEY.match(key) and "\n" not in given:
            return [given]
        return [p.rstrip() for p in PATCHED.findall(given)] if not deep or re.search("patch|diff|input", key, re.IGNORECASE) else []
    if deep > 5 or not isinstance(given, (dict, list)):
        return []
    pairs = given.items() if isinstance(given, dict) else ((key, v) for v in given)
    keys = [k for k, v in given.items() if isinstance(v, dict) or re.search(r"[./\\]", str(k))] if isinstance(given, dict) else []      # {"changes": {"a.txt": ...}}
    return keys + [p for k, v in pairs for p in paths_in(v, str(k), deep + 1)]


def alike(path: str) -> str:
    """One spelling for a file: Windows and macOS take other letters' case, macOS an accent as a letter of its own, Windows
    also `a.json.` and `a.json::$DATA`."""
    if os.name == "nt":
        drive, rest = os.path.splitdrive(re.sub(r"^\\\\\?\\(UNC\\)?", lambda m: "\\\\" if m[1] else "", path))
        path = drive + re.sub(r"(:[^\\/]*|[. ]+)(?=[\\/]|$)", "", rest)
    return unicodedata.normalize("NFC", os.path.normcase(path)).casefold()


def values_of(option: dict) -> list[str]:
    """The values a select option offers, plain or grouped."""
    out = []
    for o in _list(option.get("options")):
        o = _dict(o)
        out += [_dict(x).get("value") for x in _list(o["options"])] if "options" in o else [o.get("value")]
    return [v for v in out if isinstance(v, str)]


def deny(params: dict) -> tuple[dict, dict]:
    """(the answer to a permission request, what was refused). The one place that answers them. A question for the
    person can arrive the same way (a tool call id starting `interaction_`): its options are answers, so none is
    picked. `reject_always` is not used: the agent may keep it as a rule after this run."""
    call = _dict(params.get("toolCall"))
    question = str(call.get("toolCallId") or "").startswith("interaction_")
    refused = {"tool": _short(call.get("name") or call.get("kind") or "?", 80), "kind": call.get("kind"),
               "title": _short(call.get("title")), "question": question}
    if not question:
        for o in _list(params.get("options")):
            o = _dict(o)
            if o.get("kind") == "reject_once" and isinstance(o.get("optionId"), str):
                return {"outcome": {"outcome": "selected", "optionId": o["optionId"]}}, refused
    return {"outcome": {"outcome": "cancelled"}}, refused


def quota_used_up(name: str, model: str | None, version: str) -> dict | None:
    """{"resets_at"} when the agent's own program says that this model's quota is used up; None: it is not, or it
    cannot be told (no such command in this version, no answer, no model named)."""
    try:
        import_ccx()
        from ccx import cliparts
        from ccx.agents import bin_argv, can_ask, get
        cliparts.ASK_IN_OWN_GROUP = False
        ad = get(name)
        if not ad.ask_quota or not can_ask(name, version) or not re.fullmatch(r"[a-z][\w.]*-[\w.-]+", model or ""):
            return None                      # "default" or a name for people does not say which quota it is on
        rows = ad.ask_quota(bin_argv(name), dict(os.environ))
        group = ad.quota_group(model) if ad.quota_group else None
        spent = [r for r in rows if (group is None or r.get("group") == group) and r["used"] >= 1
                 and (r.get("resets_at") or time.time() + 1) > time.time()]
        return {"resets_at": max((r.get("resets_at") or 0 for r in spent), default=0) or None} if spent else None
    except Exception:  # noqa: BLE001 — a question on the side never ends the run
        return None


def import_ccx() -> None:
    """-I: ccx itself is not importable until its folder is named."""
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)


class Agent:
    """The agent process and its JSON-RPC line stream."""

    def __init__(self, argv: list[str], own_group: bool = False):
        self.own_group = own_group        # this program leads a process group with nothing else of anyone's in it
        if os.name == "nt" and argv[0].lower().endswith((".cmd", ".bat")):
            import_ccx()
            from ccx.semantic_cli import launch_argv
            argv = launch_argv(argv)            # a batch shim never gets an argument cmd.exe would re-interpret
        self.name = Path(argv[0]).name
        # same process group and console as this program: ccx's kill_tree reaches both
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines: queue.Queue = queue.Queue()
        self.noise = ""                   # the last line that was not a protocol message
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()
        self.errors = threading.Thread(target=self._pass_on, daemon=True)
        self.errors.start()

    def _pass_on(self) -> None:
        """Its stderr, on to ccx's own reader, without the key."""
        try:
            for raw in self.proc.stderr:
                # other bytes stay as they are: ccx's reader knows the code page of a Windows console
                sys.stderr.buffer.write(hidden(raw.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape"))
                sys.stderr.buffer.flush()
        except (OSError, ValueError):
            pass

    def _read(self) -> None:
        try:
            for raw in self.proc.stdout:
                self.lines.put(raw)
        except (OSError, ValueError):
            pass
        self.lines.put(None)

    def send(self, message: dict) -> None:
        try:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode("utf-8") + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass                          # it is gone: the reader sees the end of its output and says so

    def receive(self, deadline: float | None, idle=None) -> dict | None:
        """The next message; None = the deadline passed. `idle()` is called while none comes. Raises Failed at the end of the stream or on a broken one."""
        while True:
            left = None if deadline is None else deadline - time.monotonic()
            over = self.proc.poll() is not None      # what it printed last is in the queue within DRAIN_S
            wait = DRAIN_S if over else POLL_S
            try:
                raw = self.lines.get(timeout=wait if left is None else max(0.0, min(wait, left)))
            except queue.Empty:
                if over:         # gone, but a process it started still holds its output open: no end of file will come
                    raise Failed(self._ended(), "gone") from None
                if left is not None and left <= 0:
                    return None
                if idle:
                    idle()
                continue
            if raw is None:
                raise Failed(self._ended(), "gone")
            text = raw.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except (ValueError, RecursionError):
                msg = None
            if isinstance(msg, dict):
                return msg
            if text[0] == "{":
                # a protocol message cut short or mixed up: what it answered will never come, so waiting is pointless
                raise Failed(f"{self.name} sent a broken protocol message: {_short(text, 200)}")
            self.noise = text

    def _ended(self) -> str:
        try:
            code = self.proc.wait(EXIT_GRACE_S)
        except subprocess.TimeoutExpired:
            code = "none yet"
        return (f"{self.name} stopped before the task was finished (exit code {code})"
                + (f"; last output: {_short(self.noise, 300)}" if self.noise else ""))

    def abort(self) -> None:
        """End it now, with the commands it is running: ccx sees this program end by itself and so kills nothing, and
        may start the next attempt in the same folder. On POSIX that is this program's own process group, which ccx
        made for this run; without one (imported, or not its leader) only the agent itself is ended."""
        if os.name == "nt":
            self._taskkill()
        elif self.own_group:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            try:
                os.killpg(os.getpgrp(), signal.SIGTERM)
            except OSError:                  # the result is still to be told
                pass
        self.close(0.5)

    def _taskkill(self) -> None:
        try:
            root = os.environ.get("SystemRoot") or r"C:\Windows"
            subprocess.run([str(Path(root) / "System32" / "taskkill.exe"), "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass

    def close(self, grace: float | None = None) -> bool:
        """End it: closed stdin is ACP's normal goodbye; then the process we started, by its own pid. True when it left by
        itself, so that its exit code is its own."""
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(EXIT_GRACE_S if grace is None else grace)
            return True
        except subprocess.TimeoutExpired:
            pass
        if os.name == "nt":              # what it started too
            self._taskkill()
        for end in (self.proc.terminate, self.proc.kill):
            try:
                end()
                self.proc.wait(2)
                return False
            except (OSError, subprocess.TimeoutExpired):
                continue
        return False


def counts(t: dict) -> dict:
    """One usage report in ccx's four numbers. `input` is what was not cached: an agent whose total is input + output
    counts the cached part inside its input (Qwen Code), one whose total also adds the cached part does not (agy)."""
    def n(key: str) -> int:
        v = t.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
    fresh, cached, out = n("inputTokens"), n("cachedReadTokens"), n("outputTokens")
    total, thought = n("totalTokens"), n("thoughtTokens")
    if cached <= fresh and total in (fresh + out, fresh + out + thought):
        fresh -= cached
        out = total - fresh - cached         # with its thinking, where that is counted beside the answer
    return {"input": fresh, "cached": cached, "cache_write": n("cachedWriteTokens"), "output": out}


class UsageLog:
    """The program's own record of its requests, for one that keeps it and says less over ACP: nothing (Kimi Code
    2.10.2), or not the requests it makes for itself (Qwen Code 0.30.9). `about` says
    which JSON lines files, which of their lines are this session's requests, and how a line names
    the numbers. Only what came after `start` counts."""
    KEYS = {"input": "inputTokens", "cached": "cachedReadTokens", "cache_write": "cachedWriteTokens",
            "output": "outputTokens", "thinking": "thoughtTokens", "total": "totalTokens"}

    def __init__(self, about: dict):
        self.about, self.before = about, {}

    def files(self, session: str | None) -> list[Path]:
        if not session or not re.fullmatch(r"[\w-][\w.-]*", session):        # it becomes part of a path
            return []
        return [f for f in Path.home().glob(self.about["files"].removeprefix("~/").replace("{session}", session))
                if f.is_file()]

    def start(self, session: str | None) -> None:
        self.before = {f: f.stat().st_size for f in self.files(session)}

    def read(self, session: str | None) -> dict:
        out, about = counts({}), self.about
        for f in self.files(session):
            with open(f, "rb") as h:
                h.seek(self.before.get(f, 0))
                for raw in h:
                    try:
                        line = _dict(json.loads(raw))
                    except (ValueError, RecursionError):
                        continue
                    if about.get("line_type") and line.get("type") != about["line_type"]:
                        continue
                    if about.get("session") and line.get(about["session"]) != session:
                        continue
                    seen = _dict(line.get(about["object"])) if about.get("object") else line
                    one = counts({theirs: seen.get(about[ours]) for ours, theirs in self.KEYS.items() if about.get(ours)})
                    out = {k: v + one[k] for k, v in out.items()}
        return out


class Client:
    def __init__(self, agent: Agent, opts: dict):
        self.agent, self.opts = agent, opts
        self.session: str | None = None
        self.options: list[dict] = []        # the session's configOptions, as last reported
        self.modes: list[str] = []
        self.kinds: dict[str, str | None] = {}         # tool call -> what kind it was said to be
        self.chosen: dict[str, str] = {}     # category -> the value this run was given
        self.level_in_name = False           # the model was asked for as <model>-<level>
        self.busy = False                    # the task is running (a change of model or mode now is the agent's own)
        self.quiet = False                   # session/load replays the old conversation: not this run's output
        self.usage = counts({})
        self.log = UsageLog(json.loads(opts["usage-log"])) if opts["usage-log"] else None
        self.logged_at = 0.0                 # when that was last read while it works
        self.last_told = counts({})
        self.mode_now: str | None = None     # as the session said when it was opened
        self.slowed_at: float | None = None  # refused for speed since then, and nothing got through
        self.refusal = ""
        self.held = ""                       # text not passed on yet: say()
        self.requests = counts({})           # this turn, for an agent that reports each request by itself
        self.turn_usage: dict | None = None
        self.refused: list[dict] = []
        self.said: list[str] = []            # the messages of this turn; the last one is the answer
        self.message_id = None
        self.alive_at = 0.0
        self.version = ""                    # what the agent says it is
        self.running: set = set()            # tool calls that have not ended: their silence is not the model's
        self.heard()

    # --- requests -----------------------------------------------------------------------------------------------
    def call(self, method: str, params: dict, timed: bool = True) -> dict:
        self.agent.next_id += 1
        mine = self.agent.next_id
        self.agent.send({"id": mine, "method": method, "params": params})
        deadline = time.monotonic() + HANDSHAKE_S if timed else None
        while True:
            msg = self.agent.receive(deadline, None if timed else self.idle)
            self.heard()
            if msg is None:
                raise Failed(f"{self.agent.name} did not answer {method} within {HANDSHAKE_S:.0f}s")
            if "method" in msg:
                self.incoming(msg)
            elif msg.get("id") == mine:
                if "error" in msg:
                    e = _dict(msg["error"])
                    text = _short(e.get("message") or msg["error"], 600)
                    data = _short(json.dumps(hidden(e["data"]), ensure_ascii=False), 300) if e.get("data") else ""
                    raise Failed(f"{method}: {text}{' ' + data if data else ''}",
                                 "auth" if e.get("code") == AUTH_REQUIRED else "rpc")
                if not isinstance(msg.get("result"), dict):
                    raise Failed(f"{self.agent.name} answered {method} without a result")
                return msg["result"]

    # --- silence -------------------------------------------------------------------------------------------------
    def heard(self) -> None:
        self.heard_at, self.ask_at, self.spent = time.monotonic(), SILENT_S, False

    def idle(self) -> None:
        self.tell_used()
        self.slowed()
        silent = time.monotonic() - self.heard_at
        if not self.opts["quota"] or self.running or silent < self.ask_at:
            return
        got = quota_used_up(self.opts["quota"], self.current("model"), self.version)
        if not self.agent.lines.empty():     # it spoke while the question was out
            return
        if not got:
            self.spent, self.ask_at = False, 2 * self.ask_at
        elif not self.spent:                 # once more: what it was sent before the last of it may still be answered
            self.spent, self.ask_at = True, silent + SILENT_S
        else:
            raise Failed(f"quota used up: {self.agent.name} says so when asked, and has been silent for {silent:.0f}s",
                         "quota", got["resets_at"])

    def notice(self, params: dict) -> None:
        """A notification of the agent's own (Qwen Code 0.30.9: qwen/notify/session/retry-status). Whatever its name, one
        with a `statusCode` says that the model's service refused and that the agent goes on trying: Qwen does for minutes
        when the quota is used up. Then the run ends here, so that another agent can take over. A refusal that is about
        speed (or does not say) may pass: that one ends the run only when nothing got through for RATE_LIMIT_S."""
        code, words = params.get("statusCode"), params.get("errorMessage")
        words = words if isinstance(words, str) else ""
        if params.get("active") is False:
            self.slowed_at = None
        if params.get("active") is False or not self.busy or code not in (402, 429):
            return
        self.refusal = f"with {code}" + (f": {_short(words, 300)}" if words else "")
        if code == 402 or SPENT.search(words) and not SPEED.search(words):
            raise Failed(f"quota used up: {self.agent.name} was refused {self.refusal}", "quota")
        self.slowed_at = self.slowed_at or time.monotonic()

    def slowed(self) -> None:
        if self.slowed_at and time.monotonic() - self.slowed_at > RATE_LIMIT_S:
            raise Failed(f"quota used up or rate limited: {self.agent.name} has got no answer for {RATE_LIMIT_S:.0f}s, "
                         f"refused {self.refusal}", "quota")

    def incoming(self, msg: dict) -> None:
        method, params = msg.get("method"), _dict(msg.get("params"))
        if "id" not in msg:
            if method == "session/update":
                self.update(_dict(params.get("update")))
            else:
                self.notice(params)
            self.slowed()
            return
        if method == "session/request_permission":
            answer, refused = deny(params)
            self.agent.send({"id": msg["id"], "result": answer})
            self.refused.append(refused)
            self.said.append("")             # what it said before asking is not its answer
            self.say("", True)
            emit("denied", **refused)
            return
        self.agent.send({"id": msg["id"], "error": {"code": -32601, "message": f"ccx does not offer {method}"}})

    def tell_used(self) -> None:
        """What its log says it used, for --max-usd (ccx/livecap.py): also while it is silent, as one is whose helpers work."""
        if self.log and self.busy and time.monotonic() - self.logged_at >= ALIVE_EVERY_S:
            self.logged_at = time.monotonic()
            if (now := self.used()) != self.last_told:
                self.last_told = now
                emit("usage", **now)

    # --- what the agent reports ---------------------------------------------------------------------------------
    def update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        self.tell_used()
        if kind == "config_option_update":
            if isinstance(u.get("configOptions"), list):
                self.options = [o for o in u["configOptions"] if isinstance(o, dict)]
            if self.busy:
                self.check_settings("stopped")
            for category in {"model", "mode", *self.chosen}:
                o = self.option(category)
                if o:
                    self.saw(category, o.get("currentValue"))
                elif category == "mode" and category in self.chosen and not self.modes:
                    self.saw(category, "none any more")
        elif kind == "current_mode_update":
            self.mode_now = u.get("currentModeId")
            self.saw("mode", self.mode_now)
        if self.quiet:
            return
        if kind in ("agent_message_chunk", "agent_thought_chunk", "tool_call"):
            self.slowed_at = None                            # the model answers; an update may be about a tool that still runs
        if kind == "agent_message_chunk":
            one = _dict(u.get("_meta")).get("usage")         # Qwen Code: an empty chunk after each request
            if isinstance(one, dict):
                self.requests = {k: v + self.requests[k] for k, v in counts(one).items()}
                if not self.log:
                    emit("usage", **self.total())
            text = _dict(u.get("content")).get("text")
            if isinstance(text, str) and text:
                if not self.said or u.get("messageId") != self.message_id:
                    self.said.append("")
                    self.say("", True)
                self.message_id = u.get("messageId")
                self.said[-1] += text
                self.say(text)
        elif kind in ("tool_call", "tool_call_update"):
            self.check_paths(u)
            self.say("", True)
            if kind == "tool_call":
                self.said.append("")         # what it says after a tool call is a new message, ids or not
                if u.get("name") == "ask_question":       # nobody is there to answer; it ends the turn like a refusal
                    asked = {"tool": "ask_question", "kind": u.get("kind"), "title": "a question for the person",
                             "question": True}
                    self.refused.append(asked)
                    emit("denied", **asked)
            # an update carries only what changed: one without a status says nothing about whether it still runs
            call, status = str(u.get("toolCallId")), u.get("status")
            if status in ("completed", "failed"):
                self.running.discard(call)
            elif status or kind == "tool_call":
                self.running.add(call)
            emit("tool", id=u.get("toolCallId"), tool=_short(u.get("name") or u.get("kind"), 80),
                 kind=u.get("kind"), title=_short(u.get("title")), status=u.get("status"))
        elif kind == "usage_update":
            for v in _dict(u.get("_meta")).values():         # Antigravity: the turn's counts so far
                if isinstance(_dict(v).get("turnUsage"), dict):
                    self.turn_usage = v["turnUsage"]
                    emit("usage", **self.total())
        elif time.monotonic() - self.alive_at >= ALIVE_EVERY_S:      # thinking: say it is alive, not what it thinks
            self.alive_at = time.monotonic()
            emit("alive", what=_short(kind, 80))

    def say(self, text: str, all_of_it: bool = False) -> None:
        """Pass its words on a line at a time, a long line up to its last word (and the "Bearer" before it): a key
        in two pieces would not be recognised in either. A run killed from outside loses what is still held here."""
        self.held += text
        cut = len(self.held) if all_of_it else self.held.rfind("\n") + 1
        if not cut and len(self.held) > 2000:
            cut = self.held.rfind(" ") + 1
            if self.held[:cut].endswith("earer "):
                cut = self.held.rfind(" ", 0, cut - 1) + 1
        if cut:
            emit("text", text=self.held[:cut])
            self.held = self.held[cut:]
        elif text and time.monotonic() - self.alive_at >= ALIVE_EVERY_S:
            self.alive_at = time.monotonic()
            emit("alive", what="text")

    def saw(self, category: str, value) -> None:
        """A report of the current model or mode: a run does not go on with one it was not given. Before the task is
        sent the reports are the settings' own way to the chosen value."""
        want = self.chosen.get(category)
        if self.busy and want and isinstance(value, str) and value != want:
            raise Failed(f"{self.agent.name} changed its {category} from {want} to {_short(value, 80)} during the run; "
                         "stopped")

    def check_paths(self, u: dict) -> None:
        """A program that loads settings of the repository may do so the moment they are written, in the same run:
        it is ended when it says that it changes one. It does not wait for
        an answer, so the file may be there by then; the next run asks the person about it."""
        if not self.opts["repo-file"]:
            return
        call = str(u.get("toolCallId"))
        before = self.kinds.get(call) if u.get("sessionUpdate") == "tool_call_update" else None     # it may leave it out
        kind = self.kinds[call] = u.get("kind") or before
        if kind in ONLY_LOOKS:
            return
        named = [_dict(x).get("path") for x in (*_list(u.get("locations")), *_list(u.get("content")))]
        for path in [*named, *paths_in(u.get("rawInput"))]:
            if isinstance(path, str) and (hit := self.held_file(path)):
                raise Failed(f"{self.agent.name} was about to change {hit}, a file it takes settings from or starts programs "
                             "by; stopped. Look at that file; make the change yourself or give it to another AI", "refused")

    def held_file(self, path: str) -> str | None:
        """Which of the files this run may not change `path` names, by its name and by where its links lead. Only below
        the repository's top folder: what is outside is not the repository's."""
        if path.lower().startswith("file://"):
            path = unquote(path[7:].lstrip("/") if os.name == "nt" else path[7:])
        if os.name == "nt":
            path = re.sub(r"^/([A-Za-z])/", r"\1:/", path)          # as Git Bash writes it
        try:
            both = [os.path.join(os.getcwd(), p) for p in {path, os.path.expanduser(path)}]       # not every program knows `~`
            places = {p for full in both for p in (os.path.normpath(full), os.path.realpath(full), os.path.join(
                os.path.realpath(os.path.dirname(full)), os.path.basename(full)))}
            top = os.path.realpath(self.opts["repo-top"] or os.getcwd())
            base = alike(top).rstrip(os.sep) + os.sep
            own = {alike(os.path.realpath(f)) for f in self.opts["repo-own"]}
        except (OSError, ValueError):
            return _short(path, 200)                     # a name nobody can make sense of: not one to let through
        for place in places:
            if alike(place) in own:
                return os.path.relpath(place, top) if place.startswith(top) else os.path.basename(place)
            if alike(place).startswith(base):
                low = alike(place)[len(base) - 1:].replace("\\", "/") + "/"
                if hit := next((f for f in self.opts["repo-file"] if f"/{alike(f)}/".replace("\\", "/") in low), None):
                    return hit
        return None

    def total(self) -> dict:
        now = counts(_dict(self.turn_usage)) if self.turn_usage is not None else self.requests
        return {k: self.usage[k] + now[k] for k in now}

    def used(self) -> dict:
        """The whole run's numbers, so far or at its end: what it wrote down or what it said, whichever is more. Either can
        lack some: the requests it does not mention, or the lines it did not get to write."""
        try:
            wrote = self.log.read(self.session) if self.log else {}
        except OSError:
            wrote = {}
        return max(wrote, self.total(), key=lambda t: sum(t.values()))

    # --- the session --------------------------------------------------------------------------------------------
    def option(self, category: str) -> dict | None:
        """A session setting by its category, or by its id where the agent names no category."""
        found = [o for o in self.options if o.get("category") == category] or \
                [o for o in self.options if o.get("id") == category]
        return found[0] if found else None

    def set(self, category: str, value: str) -> None:
        o = self.option(category)
        r = self.call("session/set_config_option", {"sessionId": self.session, "configId": o["id"], "value": value})
        if isinstance(r.get("configOptions"), list):
            self.options = [x for x in r["configOptions"] if isinstance(x, dict)]

    def current(self, category: str) -> str | None:
        v = _dict(self.option(category)).get("currentValue")
        return v if isinstance(v, str) else None

    def model_name(self) -> str | None:
        """The current model, written the way it was asked for."""
        model, level = self.current("model"), self.current("thought_level")
        return f"{model}-{level}" if self.level_in_name and model and level else model

    def open(self) -> None:
        init = self.call("initialize", {"protocolVersion": PROTOCOL, "clientCapabilities": {},
                                        "clientInfo": {"name": "ccx", "version": "1"}})
        if init.get("protocolVersion") != PROTOCOL:
            raise Failed(f"{self.agent.name} speaks ACP version {init.get('protocolVersion')!r}; ccx speaks {PROTOCOL}")
        can = _dict(init.get("agentCapabilities"))
        where = {"cwd": os.getcwd(), "mcpServers": []}
        asked = self.opts["session"]
        if not asked:
            r = self.call("session/new", where)
            self.session = r.get("sessionId")
        else:
            if "resume" in _dict(can.get("sessionCapabilities")):
                method = "session/resume"
            elif can.get("loadSession"):
                method = "session/load"
            else:
                raise Failed(f"{self.agent.name} cannot continue an earlier session over ACP; nothing was started")
            self.quiet = True
            r = self.call(method, {"sessionId": asked, **where})
            self.quiet = False
            self.session = asked
        if not isinstance(self.session, str) or not self.session:
            raise Failed(f"{self.agent.name} opened no session")
        if self.log:                         # before anything can fail: an earlier session's requests are not this run's
            self.log.start(self.session)
        self.version = str(_dict(init.get("agentInfo")).get("version") or "")
        self.options = [o for o in _list(r.get("configOptions")) if isinstance(o, dict)]
        self.modes = [m["id"] for m in _list(_dict(r.get("modes")).get("availableModes"))
                      if isinstance(_dict(m).get("id"), str)]
        self.mode_now = _dict(r.get("modes")).get("currentModeId")
        self.pick_mode()
        self.pick_settings()
        self.pick_model()
        info = _dict(init.get("agentInfo"))
        for category, want in self.chosen.items():       # as it stands now, after every setting
            now = self.current(category)
            if now != want and (now is not None or category == "mode" and not self.modes):
                raise Failed(f"asked for {category} {want}, but {self.agent.name} reports {now or 'none any more'}; the task was not sent")
        if self.modes and self.chosen.get("mode") not in (None, self.mode_now):
            raise Failed(f"asked for mode {self.chosen['mode']}, but {self.agent.name} reports {self.mode_now}; the task was not sent")
        self.check_settings("the task was not sent")
        emit("session", session_id=self.session, agent=_short(f"{info.get('name') or ''} {info.get('version') or ''}", 120),
             model=self.model_name(), effort=self.current("thought_level"), mode=self.chosen.get("mode"))

    def pick_mode(self) -> None:
        """The first wanted mode this session offers. None of them: the run is not started, because in a mode ccx did
        not choose nobody knows what goes without asking. No mode wanted ([permissions] names none, the person's own
        change of it): the session keeps its default."""
        wanted = self.opts["mode"]
        if not wanted:
            return
        option = self.option("mode")
        offered = self.modes or (values_of(option) if option else [])
        mode = next((m for m in wanted if m in offered), None)
        if mode is None:
            raise Failed(f"{self.agent.name} offers no mode {' or '.join(wanted)} (it offers: "
                         f"{', '.join(offered) or 'none'}); nothing was started", "refused")
        self.chosen["mode"] = mode
        if self.modes:
            said = self.current("mode")      # reported there too, by some
            if mode != self.mode_now or said not in (None, mode):      # Kimi Code answers "Already in plan mode" with an error
                self.mode_now = None
                before = self.option("mode")
                self.call("session/set_mode", {"sessionId": self.session, "modeId": mode})
                self.mode_now = self.mode_now or mode            # what it reported meanwhile counts, also as an option
                if before and self.option("mode") is before:     # that report is from before
                    before["currentValue"] = mode
        else:
            self.set("mode", mode)

    def pick_settings(self) -> None:
        """The settings that keep this program from doing everything unasked, whatever the person has set for themselves.
        One it does not offer stops the run: nobody knows then what goes without asking."""
        for name, _, value in (s.partition("=") for s in self.opts["setting"]):
            option = self.option(name)
            if option and option.get("category") in ("mode", "model", "thought_level"):
                raise Failed(f"the setting {name} is the session's {option['category']}; nothing was started", "refused")
            if option is None or value not in values_of(option):
                raise Failed(f"{self.agent.name} offers no setting {name} = {value}; nothing was started", "refused")
            self.chosen[name] = value
            if self.current(name) != value:
                self.set(name, value)

    def check_settings(self, so: str) -> None:
        """Unlike a model or a mode, one the program no longer reports counts as lost: it holds the permissions."""
        for name, _, value in (s.partition("=") for s in self.opts["setting"]):
            if self.current(name) != value:
                raise Failed(f"{self.agent.name} does not confirm {name} = {value}; {so}", "refused")

    def pick_model(self) -> None:
        """The model asked for, checked against what the session offers and read back; none asked for: the account's
        own. A name the agent does not offer stops here, before anything is spent."""
        model, effort = self.opts["model"], self.opts["effort"]
        if model:
            option = self.option("model")
            if option is None:
                raise Failed(f"{self.agent.name} does not take a model over ACP; the task was not sent (leave --model out "
                             "to use the account's own)")
            offered = values_of(option)
            base, _, level = model.rpartition("-")
            if model in offered:
                name = model
            elif level in LEVELS and base in offered:      # `agy models` writes gemini-x-high for x at level high
                name, effort = base, level
                self.level_in_name = True
            else:
                raise Failed(f"unknown model {model}: this session offers {', '.join(offered) or 'none'}; nothing was "
                             "started", "model")
            self.chosen["model"] = name
            self.set("model", name)
            if self.current("model") is None:
                raise Failed(f"{self.agent.name} does not say whether it took model {name}; the task was not sent")
        level = self.option("thought_level")
        # an effort this model does not have is not an error: the session keeps its own, and acp.session says which
        if effort and level and effort in values_of(level) and effort != level.get("currentValue"):
            self.set("thought_level", effort)

    # --- the task ----------------------------------------------------------------------------------------------
    def turn(self, text: str) -> tuple[str, str]:
        """One message to the agent: (why it stopped, what it said last). Said before its last tool call or request is
        not an answer, and may hold JSON of its own: then the answer is empty."""
        self.said, self.message_id, self.turn_usage, self.requests = [], None, None, counts({})
        self.running.clear()
        r = self.call("session/prompt", {"sessionId": self.session, "prompt": [{"type": "text", "text": text}]},
                      timed=False)
        self.say("", True)
        self.slowed_at = None
        whole = r.get("usage") or _dict(r.get("_meta")).get("usage")     # Grok 1.0.118: under _meta
        if isinstance(whole, dict):
            self.turn_usage = whole
        self.usage, self.turn_usage, self.requests = self.total(), None, counts({})
        reason = r.get("stopReason")
        if not isinstance(reason, str):
            raise Failed(f"{self.agent.name} ended the turn without saying why")
        return reason, (self.said or [""])[-1]

    def run(self, task: str) -> None:
        self.open()
        self.busy = True
        text, turns = task, 0
        while True:
            before = len(self.refused)
            reason, answer = self.turn(text)
            turns += 1
            new = self.refused[before:]
            # "cancelled": nobody here cancelled; Grok Build 1.0.118 calls it that when a request was refused
            if reason not in ("end_turn", "cancelled") or not new or has_json_object(answer) or turns > FOLLOW_UPS:
                break
            text = FOLLOW_UP.format(what="; ".join(dict.fromkeys(f"{r['tool']} ({r['title']})" for r in new))[:800])
        self.busy = False
        module = self.opts.get("module")
        done = dict(session_id=self.session, stop_reason=reason, text=answer, turns=turns)
        if not self.log:                     # now: a stop while the program is on its way out must not lose the answer
            emit("result", **done, usage=self.used(), denied=len(self.refused), model=self.model_name())
        left = self.agent.close() if self.log or module else False       # the log's last line is written on the way out
        # The ACP client can exit zero even when the program died after sending its last words.
        if module and left and self.agent.proc.returncode != 0:
            emit("result", session_id=self.session, stop_reason=None, text="", usage=self.used(),
                 error=f"{module} did not exit cleanly (exit code {self.agent.proc.returncode})", kind="error",
                 denied=len(self.refused), model=self.model_name())
        elif self.log:
            emit("result", **done, usage=self.used(), denied=len(self.refused), model=self.model_name())


def parse_args(argv: list[str]) -> tuple[dict, list[str]]:
    opts: dict = {"session": None, "model": None, "effort": None, "quota": None, "usage-log": None, "mode": [], "setting": [],
                  "module": None, "repo-top": None, "repo-file": [], "repo-own": []}
    i = 0
    while i < len(argv) and argv[i] != "--":
        key = argv[i][2:] if argv[i].startswith("--") else ""
        if key not in opts or i + 1 >= len(argv):
            raise SystemExit(f"acp_client: unexpected argument {argv[i]!r}")
        if isinstance(opts[key], list):
            opts[key].append(argv[i + 1])
        else:
            opts[key] = argv[i + 1]
        i += 2
    if not argv[i + 1:]:
        raise SystemExit("acp_client: no agent command after --")
    return opts, argv[i + 1:]


def main(argv: list[str], own_group: bool = False) -> int:
    opts, command = parse_args(argv)
    SECRETS[:] = own_secrets()
    emit("start")                         # from here on the stream is this program's: without acp.result it was cut off
    task = sys.stdin.buffer.read().decode("utf-8", "replace").replace("\r\n", "\n")
    agent = client = None
    try:
        bad = [a for a in command[1:] if a.split("=", 1)[0] in APPROVE_ALL]
        if bad:
            raise Failed(f"{bad[0]} approves everything by itself; ccx does not start an agent over ACP with it. Take it "
                         "out of [permissions] in tiers.toml", "refused")
        agent = Agent(command, own_group)
        client = Client(agent, opts)
        client.run(task)
        return 0
    except (Failed, OSError, ValueError) as e:
        if client:
            client.say("", True)
        if agent and client and client.busy:
            agent.send({"method": "session/cancel", "params": {"sessionId": client.session}})
        own_log = agent and client and client.log
        if own_log:                          # first: the last line of its own record is written on the way out
            agent.abort()
        emit("result", session_id=client.session if client else None, stop_reason=None, text="",
             error=str(e) if isinstance(e, Failed) else f"could not start the agent: {e}",
             kind=getattr(e, "kind", "error"), resets_at=getattr(e, "resets_at", None), usage=client.used() if client else {},
             denied=len(client.refused) if client else 0, model=client.model_name() if client else None)
        if agent and not own_log:
            agent.abort()
        return 1
    finally:
        if agent:
            agent.close()
            agent.errors.join(DRAIN_S)       # its last words; a process it left may hold the pipe open


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], own_group=os.name != "nt" and os.getpgrp() == os.getpid()))
