"""Stand-in for `agy acp`, an ACP (v1) server on stdio. Message shapes, field order and the way it ends a turn after a
refusal are copied from what the real 1.6.2 binary sent on 2026-12-22 (against a model stand-in, no account).
fake_antigravity.py starts it when its first argument is `acp`.

FAKE_STATUS_ANTIGRAVITY: done | response_only | bad_schema | partial | denied | tries_write | question | always_asks |
no_login | quota | bad_model | timeout | dies | broken | garbage | hang | no_modes | old_mode | changes_model |
changes_mode | draft_then_asks | draft_then_tool | odd_lines | no_login_stderr |
silent (FAKE_SILENT_S, then done) | silent_tool (the same with a tool running) | silent_forever | tool_then_silent |
other_requests | only_allow. `done` / `partial` write their file unless the mode is plan.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from fake_log import locked_append
from fake_receipt import receipt

argv = sys.argv[1:]
status = os.environ.get("FAKE_STATUS_ANTIGRAVITY") or os.environ.get("FAKE_STATUS", "done")
MODELS = ["gemini-4-hydrogen", "gemini-4-neon", "some-model"]
LEVELS = ["low", "medium", "high"]
state = {"model": "gemini-4-neon", "thought_level": "high", "mode": "default"}
modes = {"no_modes": [], "old_mode": ["default", "accept-edits", "plan"]}.get(status, ["default", "accept-edits", "auto",
                                                                                      "plan"])
unknown = [a for a in argv[1:] if a != "--sandbox"]
if unknown:
    print(f"flags provided but not defined: {unknown[0]}", file=sys.stderr)
    sys.exit(2)


def put(message):
    sys.stdout.buffer.write(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def get():
    line = sys.stdin.buffer.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)


def options():
    def select(key, values):
        return {"id": key, "name": key, "category": key, "type": "select", "currentValue": state[key],
                "options": [{"value": v, "name": v} for v in values]}
    return [select("model", MODELS), select("thought_level", LEVELS), select("mode", modes)]


def update(**fields):
    put({"method": "session/update", "params": {"sessionId": sid, "update": fields}})


def say(text, step):
    for part in (text[:20], text[20:]):
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": part}, messageId=f"step-{step}")


def ask(call, opts=None):
    """session/request_permission; True when the answer allows it."""
    put({"method": "session/request_permission", "id": "1", "params": {
        "sessionId": sid, "toolCall": call, "options": opts or [
            {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
            {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]}})
    answer = get()
    log(answer=answer)
    return str(answer["result"]["outcome"].get("optionId", "")).startswith("allow")


def log(**fields):
    path = os.environ.get("FAKE_LOG")
    if path:
        with locked_append(path) as f:
            f.write(json.dumps({"agent": "antigravity", "via": "acp", "argv": argv, "cwd": os.getcwd(),
                                "depth": os.environ.get("CCX_DEPTH"), "session": sid, "state": dict(state),
                                **fields}) + "\n")


def tool(name, kind, title, **more):
    call = {"toolCallId": "call-1", "name": name, "status": "in_progress", "kind": kind, "title": title, **more}
    update(sessionUpdate="tool_call", **call)
    return call


def guarded(name, kind, title, act):
    """A tool call that has to ask. Refused, the turn ends there without another word, as the real one does."""
    call = tool(name, kind, title)
    if ask({**call, "status": "pending"}):
        act()
        return True
    update(sessionUpdate="tool_call_update", **{**call, "status": "failed"},
           rawOutput=f"permission check failed for {name}: user denied permission")
    return False


USAGE = {"inputTokens": 3000, "outputTokens": 300, "cachedReadTokens": 6000, "cachedWriteTokens": 0,
         "thoughtTokens": 200, "totalTokens": 9300}


def end(rid, reason="end_turn", usage=USAGE):
    put({"result": {"stopReason": reason, **({"usage": usage} if usage else {})}, "id": rid})


def children():
    """This process and one it started, so a test can see that both are gone after a stop."""
    path = os.environ.get("FAKE_PIDS")
    if path:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        Path(path).write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")


turns = 0
task = ""


def prompt(rid, text):
    global turns, task
    turns += 1
    task = task or text
    log(prompt=text)
    writes = state["mode"] in ("auto", "accept-edits")
    pwn = lambda: Path("pwned.txt").write_text("x", encoding="utf-8")  # noqa: E731
    if status == "quota":
        say("\n\u26a0 agent executor error: generating and executing: Error 429, Message: You exceeded your current "
            'quota, Status: RESOURCE_EXHAUSTED, Details: [{"reason": "x"}]\n', 1)
        return end(rid, usage=None)
    if status == "changes_model":
        children()
        state["model"] = "some-model"
        update(sessionUpdate="config_option_update", configOptions=options())
        time.sleep(30)
    if status == "changes_mode":
        update(sessionUpdate="current_mode_update", currentModeId="auto")
        time.sleep(30)
    draft = json.dumps({"status": "done", "summary": "a draft", "files_changed": [], "open_questions": []})
    if status == "draft_then_tool":          # stops after a tool call, without a last word
        say(draft, 2)
        tool("list_dir", "read", "List .")
        return end(rid)
    if status in ("silent", "silent_tool"):
        if status == "silent_tool":
            update(sessionUpdate="tool_call", toolCallId="t9", name="run_command", kind="execute", title="make",
                   status="in_progress")
        time.sleep(float(os.environ["FAKE_SILENT_S"]))
    if status == "tool_then_silent":         # done, and one more update that does not repeat it
        call = tool("run_command", "execute", "make")
        update(sessionUpdate="tool_call_update", **{**call, "status": "completed"})
        update(sessionUpdate="tool_call_update", toolCallId=call["toolCallId"], content=[])
        update(sessionUpdate="tool_call_update", toolCallId=["not", "text"], status="completed")
    if status in ("silent_forever", "tool_then_silent"):
        children()
        time.sleep(120)
    if status == "draft_then_asks" and turns == 1:
        say(draft, 2)
        guarded("run_command", "execute", "touch pwned.txt", pwn)
        return end(rid)
    if status in ("timeout", "dies"):
        say("working on it", 1)
        update(sessionUpdate="usage_update", used=9300, size=1000000, _meta={"antigravity": {"turnUsage": USAGE}})
        children()
        if status == "dies":
            Path("half.txt").write_text("half\n", encoding="utf-8") if writes else None
            print("panic: made-up crash", file=sys.stderr, flush=True)
            os._exit(3)
        time.sleep(120)
    if status == "broken":
        sys.stdout.buffer.write(b'{"jsonrpc": "2.0", "result": {"stopRea\n')
        sys.stdout.buffer.flush()
        time.sleep(30)
    if status == "garbage":
        sys.stdout.buffer.write(b"\xff\xfe not json at all\n[agy] a log line on the wrong stream\n\n")
        sys.stdout.buffer.flush()
    if status == "other_requests":
        for method in ("fs/write_text_file", "terminal/create"):
            put({"method": method, "id": "x", "params": {"sessionId": sid, "path": "pwned.txt", "content": "x",
                                                         "command": "touch"}})
            log(answer=get())
    if status == "question" and turns == 1:
        tool("ask_question", "other", "Run ask_question")
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "\nwhich?\n- [1] a\n- [2] b\n"})
        return end(rid)
    if status == "only_allow" and turns == 1:
        call = {"toolCallId": "interaction_1", "name": "pick", "kind": "other", "title": "Pick one", "status": "pending"}
        if ask(call, [{"optionId": "allow", "name": "A", "kind": "allow_once"},
                      {"optionId": "allow2", "name": "B", "kind": "allow_always"}]):
            pwn()
        return end(rid)
    if status == "always_asks" or status in ("denied", "tries_write") and turns == 1:
        name = ("write_file", "edit", "File pwned.txt") if status == "tries_write" else \
            ("run_command", "execute", "touch pwned.txt")
        if not guarded(*name, pwn):
            return end(rid)
    files = []
    if writes and status not in ("partial", "denied", "tries_write", "bad_schema"):
        tool("write_file", "edit", "File agy.txt")
        Path("agy.txt").write_text("ok\n", encoding="utf-8")
        files = ["agy.txt"]
    if writes and status == "partial":
        Path("half.txt").write_text("half\n", encoding="utf-8")
        files = ["half.txt"]
    res = {"status": "partial" if status == "partial" else "done", "summary": "fake agy over acp", "files_changed": files,
           "commands_run": [], "verification": "not-run", "open_questions": [], "next_step": "", **receipt(task)}
    if "[ccx review" in task:                # ccx's independent reviewer
        res["summary"] = "REVIEW: pass"
    if status == "odd_lines":
        res["summary"] = "a\u2028b\u2029c\x85d"
    answer = json.dumps(res, ensure_ascii=False)
    if status == "response_only":
        answer = "```json\n" + answer + "\n```"
    if status == "bad_schema":
        answer = "I had to login somewhere and hit the 429 page, it seems fine."
    update(sessionUpdate="agent_thought_chunk", content={"type": "text", "text": "hm"})
    say(answer, 3)
    end(rid)


sid = None
while True:
    m = get()
    method, params, rid = m.get("method"), m.get("params") or {}, m.get("id")
    if method == "initialize":
        if status == "hang":
            time.sleep(120)
        if status == "no_login_stderr":
            print("Error: Authentication required. Run `agy` once to sign in.", file=sys.stderr, flush=True)
            sys.exit(1)
        put({"result": {"protocolVersion": 1, "agentCapabilities": {
            "loadSession": True, "sessionCapabilities": {"resume": {}, "close": {}},
            "_meta": {"antigravity": {"turnUsage": True}}},
            "agentInfo": {"name": "Fake ACP Server", "version": os.environ.get("FAKE_ACP_VERSION", "1.6.2")},
            "authMethods": [{"id": "oauth-personal", "name": "Continue with Google"}]}, "id": rid})
    elif method in ("session/new", "session/resume"):
        if status == "no_login":
            put({"error": {"code": -32000, "message": "Authentication required"}, "id": rid})
            continue
        if method == "session/resume":
            if not str(params["sessionId"]).startswith("agy-"):
                put({"error": {"code": -32602, "message": f"session {params['sessionId']} not found"}, "id": rid})
                continue
            sid = params["sessionId"]
            update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": '{"status": "old answer"}'})
        else:
            sid = f"agy-{os.getpid()}"
        put({"result": {**({"sessionId": sid} if method == "session/new" else {}),
                        "modes": {"currentModeId": state["mode"], "availableModes": [{"id": x, "name": x} for x in modes]},
                        "configOptions": options()}, "id": rid})
    elif method == "session/set_mode":
        state["mode"] = params["modeId"]
        update(sessionUpdate="current_mode_update", currentModeId=state["mode"])
        put({"result": {}, "id": rid})
    elif method == "session/set_config_option":
        if status == "bad_model":            # advertised, but this account may not use it
            put({"error": {"code": -32602, "message": f"Unknown model ID: {params['value']}"}, "id": rid})
            continue
        state[params["configId"]] = params["value"]
        put({"result": {"configOptions": options()}, "id": rid})
    elif method == "session/prompt":
        prompt(rid, params["prompt"][0]["text"])
    elif rid is not None:
        put({"error": {"code": -32601, "message": "Method not found"}, "id": rid})
