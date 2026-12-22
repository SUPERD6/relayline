"""One task over ACP (Agent Client Protocol, https://agentclientprotocol.com, v1): the small program ccx starts between
itself and an agent CLI that speaks it (`agy acp`, ...). Standard library only; nothing here is about one vendor.

    python -I acp_client.py [--session ID] [--model M] [--effort E] [--mode A [--mode B]] [--quota NAME]
                            -- <agent argv...>

stdin: the task as text, then end of file. stdout: one JSON object per line, for ccx/agents/acp.py to read:
{"type": "acp.start"|"acp.session"|"acp.text"|"acp.tool"|"acp.denied"|"acp.usage"|"acp.alive"|"acp.result", ...}.
The last one is acp.result; a stream without it means this program or the agent died, and is never a finished run.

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
likes."""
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
from pathlib import Path

PROTOCOL = 1
HANDSHAKE_S = 90.0           # each answer before the task is sent; the task itself is timed by ccx (run timeout, stall)
FOLLOW_UPS = 2
EXIT_GRACE_S = 5.0
ALIVE_EVERY_S = 5.0
SILENT_S = 60.0              # nothing heard for this long: ask whether the quota is used up; then at twice the time, ...
POLL_S, DRAIN_S = 0.5, 1.0   # how often to look whether the agent is still there; how long its last words may take
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
APPROVE_ALL = ("--dangerously-skip-permissions", "--yolo", "--approve-all", "--allow-all")   # never through ccx
AUTH_REQUIRED = -32000
LINE_ENDS = "\x85\u2028\u2029"          # what JSON leaves as it is and str.splitlines takes for a line's end
FOLLOW_UP = ("ccx (the program running you) did not allow: {what}. Nobody can approve a request or answer a question "
             "during this run, and it stays refused: do not try to reach the same thing another way. Do what is left of "
             "the task without it. Then finish with only the JSON result object asked for above, and name what you could "
             "not do under open_questions.")


class Failed(Exception):
    """The run cannot go on. `kind`: error | auth | model (this account cannot use the model that was asked for) |
    refused | quota (`resets_at`, epoch seconds, when known) | rpc (the agent's own error answer, in its words) | gone (it ended by itself, stderr may say why); acp.py
    reads what the last two are about."""

    def __init__(self, text: str, kind: str = "error", resets_at: float | None = None):
        super().__init__(text)
        self.kind, self.resets_at = kind, resets_at


def emit(event: str, **fields) -> None:
    line = json.dumps({"type": f"acp.{event}", **fields}, ensure_ascii=False)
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
    text = " ".join(str(v or "").split())
    return text if len(text) <= n else text[:n] + "..."


def has_json_object(text: str) -> bool:
    a, b = text.find("{"), text.rfind("}")
    if a == -1 or b <= a:
        return False
    try:
        return isinstance(json.loads(text[a:b + 1]), dict)
    except (ValueError, RecursionError):
        return False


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
        from ccx.agents import can_ask, get
        from ccx import runners
        runners.ASK_IN_OWN_GROUP = False
        ad = get(name)
        if not ad.ask_quota or not can_ask(name, version) or not re.fullmatch(r"[a-z][\w.]*-[\w.-]+", model or ""):
            return None                      # "default" or a name for people does not say which quota it is on
        rows = ad.ask_quota(runners.bin_argv(name), dict(os.environ))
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
        # same process group and console as this program: ccx's kill_tree reaches both. stderr goes to ccx's own reader
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines: queue.Queue = queue.Queue()
        self.noise = ""                   # the last line that was not a protocol message
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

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
            os.killpg(os.getpgrp(), signal.SIGTERM)
        self.close(0.5)

    def _taskkill(self) -> None:
        try:
            root = os.environ.get("SystemRoot") or r"C:\Windows"
            subprocess.run([str(Path(root) / "System32" / "taskkill.exe"), "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass

    def close(self, grace: float | None = None) -> None:
        """End it: closed stdin is ACP's normal goodbye; then the process we started, by its own pid."""
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(EXIT_GRACE_S if grace is None else grace)
            return
        except subprocess.TimeoutExpired:
            pass
        if os.name == "nt":              # what it started too
            self._taskkill()
        for end in (self.proc.terminate, self.proc.kill):
            try:
                end()
                self.proc.wait(2)
                return
            except (OSError, subprocess.TimeoutExpired):
                continue


class Client:
    def __init__(self, agent: Agent, opts: dict):
        self.agent, self.opts = agent, opts
        self.session: str | None = None
        self.options: list[dict] = []        # the session's configOptions, as last reported
        self.modes: list[str] = []
        self.chosen: dict[str, str] = {}     # category -> the value this run was given
        self.level_in_name = False           # the model was asked for as <model>-<level>
        self.busy = False                    # the task is running (a change of model or mode now is the agent's own)
        self.quiet = False                   # session/load replays the old conversation: not this run's output
        self.usage = dict.fromkeys(("input", "cached", "cache_write", "output"), 0)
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
                    data = _short(json.dumps(e["data"], ensure_ascii=False), 300) if e.get("data") else ""
                    raise Failed(f"{method}: {text}{' ' + data if data else ''}",
                                 "auth" if e.get("code") == AUTH_REQUIRED else "rpc")
                if not isinstance(msg.get("result"), dict):
                    raise Failed(f"{self.agent.name} answered {method} without a result")
                return msg["result"]

    # --- silence -------------------------------------------------------------------------------------------------
    def heard(self) -> None:
        self.heard_at, self.ask_at, self.spent = time.monotonic(), SILENT_S, False

    def idle(self) -> None:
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

    def incoming(self, msg: dict) -> None:
        method, params = msg.get("method"), _dict(msg.get("params"))
        if "id" not in msg:
            if method == "session/update":
                self.update(_dict(params.get("update")))
            return
        if method == "session/request_permission":
            answer, refused = deny(params)
            self.agent.send({"id": msg["id"], "result": answer})
            self.refused.append(refused)
            self.said.append("")             # what it said before asking is not its answer
            emit("denied", **refused)
            return
        self.agent.send({"id": msg["id"], "error": {"code": -32601, "message": f"ccx does not offer {method}"}})

    # --- what the agent reports ---------------------------------------------------------------------------------
    def update(self, u: dict) -> None:
        kind = u.get("sessionUpdate")
        if kind == "config_option_update":
            self.options = [o for o in _list(u.get("configOptions")) if isinstance(o, dict)] or self.options
            for category in ("model", "mode"):
                o = self.option(category)
                if o:
                    self.saw(category, o.get("currentValue"))
        elif kind == "current_mode_update":
            self.saw("mode", u.get("currentModeId"))
        if self.quiet:
            return
        if kind == "agent_message_chunk":
            text = _dict(u.get("content")).get("text")
            if isinstance(text, str) and text:
                if not self.said or u.get("messageId") != self.message_id:
                    self.said.append("")
                self.message_id = u.get("messageId")
                self.said[-1] += text
                emit("text", text=text)
        elif kind in ("tool_call", "tool_call_update"):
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

    def saw(self, category: str, value) -> None:
        """A report of the current model or mode: a run does not go on with one it was not given. Before the task is
        sent the reports are the settings' own way to the chosen value."""
        want = self.chosen.get(category)
        if self.busy and want and isinstance(value, str) and value != want:
            raise Failed(f"{self.agent.name} changed its {category} from {want} to {_short(value, 80)} during the run; "
                         "stopped")

    def total(self) -> dict:
        t = _dict(self.turn_usage)

        def n(key: str) -> int:
            v = t.get(key)
            return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
        now = {"input": n("inputTokens"), "cached": n("cachedReadTokens"), "cache_write": n("cachedWriteTokens"),
               "output": n("outputTokens")}
        return {k: self.usage[k] + now[k] for k in now}

    # --- the session --------------------------------------------------------------------------------------------
    def option(self, category: str) -> dict | None:
        """A session setting by its category, or by its id where the agent names no category."""
        found = [o for o in self.options if o.get("category") == category] or \
                [o for o in self.options if o.get("id") == category]
        return found[0] if found else None

    def set(self, category: str, value: str) -> None:
        o = self.option(category)
        r = self.call("session/set_config_option", {"sessionId": self.session, "configId": o["id"], "value": value})
        self.options = [x for x in _list(r.get("configOptions")) if isinstance(x, dict)] or self.options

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
        self.version = str(_dict(init.get("agentInfo")).get("version") or "")
        self.options = [o for o in _list(r.get("configOptions")) if isinstance(o, dict)]
        self.modes = [m["id"] for m in _list(_dict(r.get("modes")).get("availableModes"))
                      if isinstance(_dict(m).get("id"), str)]
        self.pick_mode()
        self.pick_model()
        info = _dict(init.get("agentInfo"))
        for category, want in self.chosen.items():       # as it stands now, after every setting
            now = self.current(category)
            if now is not None and now != want:
                raise Failed(f"asked for {category} {want}, but {self.agent.name} reports {now}; the task was not sent")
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
            self.call("session/set_mode", {"sessionId": self.session, "modeId": mode})
            if option:                       # reported there too: that report is from before
                option["currentValue"] = mode
        else:
            self.set("mode", mode)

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
        self.said, self.message_id, self.turn_usage = [], None, None
        self.running.clear()
        r = self.call("session/prompt", {"sessionId": self.session, "prompt": [{"type": "text", "text": text}]},
                      timed=False)
        if isinstance(r.get("usage"), dict):
            self.turn_usage = r["usage"]
        self.usage, self.turn_usage = self.total(), None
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
            if reason != "end_turn" or not new or has_json_object(answer) or turns > FOLLOW_UPS:
                break
            text = FOLLOW_UP.format(what="; ".join(dict.fromkeys(f"{r['tool']} ({r['title']})" for r in new))[:800])
        self.busy = False
        emit("result", session_id=self.session, stop_reason=reason, text=answer, usage=self.usage, turns=turns,
             denied=len(self.refused), model=self.model_name())


def parse_args(argv: list[str]) -> tuple[dict, list[str]]:
    opts: dict = {"session": None, "model": None, "effort": None, "quota": None, "mode": []}
    i = 0
    while i < len(argv) and argv[i] != "--":
        key = argv[i][2:] if argv[i].startswith("--") else ""
        if key not in opts or i + 1 >= len(argv):
            raise SystemExit(f"acp_client: unexpected argument {argv[i]!r}")
        if key == "mode":
            opts["mode"].append(argv[i + 1])
        else:
            opts[key] = argv[i + 1]
        i += 2
    if not argv[i + 1:]:
        raise SystemExit("acp_client: no agent command after --")
    return opts, argv[i + 1:]


def main(argv: list[str], own_group: bool = False) -> int:
    opts, command = parse_args(argv)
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
        emit("result", session_id=client.session if client else None, stop_reason=None, text="",
             error=str(e) if isinstance(e, Failed) else f"could not start the agent: {e}",
             kind=getattr(e, "kind", "error"), resets_at=getattr(e, "resets_at", None), usage=client.total() if client else {},
             denied=len(client.refused) if client else 0, model=client.model_name() if client else None)
        if agent:
            if client and client.busy:
                agent.send({"method": "session/cancel", "params": {"sessionId": client.session}})
            agent.abort()
        return 1
    finally:
        if agent:
            agent.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], own_group=os.name != "nt" and os.getpgrp() == os.getpid()))
