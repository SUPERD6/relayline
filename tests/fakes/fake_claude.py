"""Stand-in for `claude -p` used by tests (Claude Code 2.1.309 shapes).

--output-format stream-json (+ --verbose): system/init event first, then a final type=result event.
FAKE_STATUS: done | blocked | blocked_then_done | quota | real_quota | auth | hang | vanish (exits mid-run, no result event) |
             trickle | gone (a resume finds no conversation)
FAKE_TRANSCRIPT_OUT (hang / vanish): also write the transcript, whose final row has this output count.
FAKE_HANG_WRITE (hang / vanish): "path=content", a file it writes before that.
FAKE_FIRST_TURN (hang / vanish): it does so in a second turn: a `result` with this output count came before
(FAKE_FIRST_COST: its total_cost_usd).
FAKE_CHILD_OUT (hang / vanish): one request of a sub-agent of its own, with this output count, in the child's own file
(FAKE_CHILD_MODEL: its model; "unreadable": a folder in its place).
FAKE_BASH: shell commands it asks for, split by ";;". As Claude Code does, it calls the hooks of its --settings that match
Bash first (exit 2 refuses); it runs nothing. FAKE_HOOKS=0: it passes them over, as a start without hooks does.
real_quota replays the scrubbed Claude Code 2.1.316 refusal, then exits normally (code 0).
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path
from fake_log import locked_append  # noqa: E402  (several fakes may append at once)

argv = sys.argv[1:]
# Match ccx.runners.execute's UTF-8 pipe encoding, not Python's locale-dependent stdin.
# runpy wrappers may provide already-decoded io.StringIO instead of a byte pipe.
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
prompt, pictures = sys.stdin.read() if "-p" in argv else "", []
if "--input-format" in argv and prompt:      # stream-json: one user message, in it the text and the pictures (base64)
    parts = json.loads(prompt)["message"]["content"]
    prompt = "".join(x["text"] for x in parts if x["type"] == "text")
    pictures = [x["source"]["data"] for x in parts if x["type"] == "image"]
log = os.environ.get("FAKE_LOG")
if log:
    with locked_append(log) as f:
        f.write(json.dumps({"agent": "claude", "argv": argv, "prompt": prompt, "pictures": pictures,
                            "env_claudecode": os.environ.get("CLAUDECODE"),
                            "depth": os.environ.get("CCX_DEPTH"),
                            "base_url": os.environ.get("ANTHROPIC_BASE_URL"),
                            # names only, of the test's own fake values (#907)
                            "fake_vars": sorted(k for k, v in os.environ.items() if v.startswith("fake-")),
                            "auth_token": bool(os.environ.get("ANTHROPIC_AUTH_TOKEN")),
                            "api_key": os.environ.get("ANTHROPIC_API_KEY"),
                            "credential_vars": [k for k in os.environ if k.endswith(("_API_KEY", "_AUTH_TOKEN", "_BASE_URL"))],
                            "host_auth": [k for k in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH")
                                          if k in os.environ]}) + "\n")
if argv[:1] == ["--version"]:
    print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.316") + " (Claude Code, fake)"); sys.exit(0)
if argv[:2] == ["auth", "status"]:
    out = os.environ.get("FAKE_CLAUDE_AUTH")
    print(out if out else json.dumps({"loggedIn": True, "authMethod": "claude.ai"})); sys.exit(0)
if argv[:2] == ["plugin", "install"]:
    # FAKE_PLUGIN=fail: the install fails (exit 1); otherwise it "installs": the plugin is enabled in settings.json
    if os.environ.get("FAKE_PLUGIN") == "fail":
        print("Error: could not reach github.com", file=sys.stderr); sys.exit(1)
    # FAKE_PLUGIN=nopin: the tag is not on the remote, so a source pinned with `#vX.Y.Z` fails (the unpinned one works).
    # FAKE_PLUGIN=exists: an unpinned relayline marketplace is already there, so a pinned source is refused.
    # The message texts are illustrative (not recorded from a real run); the code only looks at the exit code.
    if os.environ.get("FAKE_PLUGIN") in ("nopin", "exists") and any("#v" in a for a in argv):
        print("fatal: Remote branch v0.0.0 not found in upstream origin" if os.environ["FAKE_PLUGIN"] == "nopin"
              else "Cannot add marketplace: its source doesn't match its entry", file=sys.stderr); sys.exit(1)
    sj = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "settings.json"
    sj.write_text(json.dumps({"enabledPlugins": {"relayline@relayline": True}}), encoding="utf-8")
    print(json.dumps({"success": True, "plugin": "relayline@relayline"})); sys.exit(0)
if argv[:1] == ["mcp"]:       # .claude.json as claude 2.1 keeps it (checked 2026-12-26): add-json, get, remove
    f = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    there = data.setdefault("mcpServers", {})
    if argv[1] == "add-json":
        there[argv[-2]] = json.loads(argv[-1])
    elif argv[-1] not in there or os.environ.get("FAKE_MCP_FAILS"):
        print(f'No MCP server named "{argv[-1]}" in user scope', file=sys.stderr); sys.exit(1)
    elif argv[1] == "remove":
        del there[argv[-1]]
    if argv[1] != "get":
        f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    sys.exit(0)

mode = os.environ.get("FAKE_STATUS_CLAUDE") or os.environ.get("FAKE_STATUS", "done")
if "--model" in argv and argv[argv.index("--model") + 1] in os.environ.get("FAKE_QUOTA_MODELS", "").split(","):
    mode = "quota"
resuming = "--resume" in argv
sid = argv[argv.index("--resume") + 1] if resuming else str(uuid.uuid4())
stream = "stream-json" in argv
if stream:
    if "--verbose" not in argv:
        print("Error: When using --print, --output-format=stream-json requires --verbose", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"type": "system", "subtype": "init", "session_id": sid, "model": "fake"}), flush=True)
    if os.environ.get("FAKE_QUOTA_CLAUDE"):
        print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
            "unifiedWindows": json.loads(os.environ["FAKE_QUOTA_CLAUDE"])}}))
    for raw in filter(None, os.environ.get("FAKE_RAW_LINES_CLAUDE", "").split("\n")):   # lines printed as they are
        print(raw, flush=True)
for n, cmd in enumerate(filter(None, os.environ.get("FAKE_BASH", "").split(";;"))):
    import subprocess
    call = {"name": "Bash", "input": {"command": cmd}}
    print(json.dumps({"type": "assistant", "session_id": sid, "message": {"id": f"msg_b{n}", "content": [
        {"type": "tool_use", "id": f"toolu_{n}", **call}]}}), flush=True)
    given = argv[argv.index("--settings") + 1] if "--settings" in argv else "{}"
    given = json.loads(given if given.startswith("{") else Path(given).read_text(encoding="utf-8"))
    refused = ""
    for entry in given.get("hooks", {}).get("PreToolUse", []) if os.environ.get("FAKE_HOOKS") != "0" else []:
        for hook in entry["hooks"] if "Bash" in entry["matcher"].split("|") else []:
            r = subprocess.run([hook["command"], *hook["args"]], capture_output=True, encoding="utf-8",
                               input=json.dumps({"tool_name": call["name"], "tool_input": call["input"]}))
            refused = r.stderr if r.returncode == 2 else refused
    print(json.dumps({"type": "user", "session_id": sid, "message": {"content": [{
        "type": "tool_result", "tool_use_id": f"toolu_{n}", "is_error": bool(refused), "content": refused or "ok"}]}}), flush=True)
if mode == "real_quota":
    sys.stdout.reconfigure(encoding="utf-8")
    fixture = Path(__file__).resolve().parents[1] / "data/real_signals/claude_rate_limit_20261031.jsonl"
    for line in fixture.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            print(line, flush=True)
    sys.exit(0)
if mode == "offline":      # as Claude Code 2.1.358 ended with no network (2026-12-24), after about 3 minutes
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "session_id": sid, "num_turns": 1,
                      "total_cost_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}, "terminal_reason": "api_error",
                      "api_error": "connection_failed",
                      "result": "API Error: No internet route: check your connection or VPN (ENETUNREACH)"}), flush=True)
    sys.exit(1)
if "[ccx review" in prompt and os.environ.get("FAKE_REVIEW_HANG"):
    mode = "hang"
if mode in ("hang", "vanish"):
    if os.environ.get("FAKE_HANG_WRITE"):
        name, _, content = os.environ["FAKE_HANG_WRITE"].partition("=")
        Path(name).write_text(content, encoding="utf-8", newline="")
    usage = {"input_tokens": 10, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 5000, "output_tokens": 300}
    if stream and os.environ.get("FAKE_FIRST_TURN"):
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": sid, "result": "",
                          "total_cost_usd": float(os.environ.get("FAKE_FIRST_COST") or 0.001),
                          "usage": {"input_tokens": 1, "output_tokens": int(os.environ["FAKE_FIRST_TURN"])}}), flush=True)
        print(json.dumps({"type": "system", "subtype": "init", "session_id": sid}), flush=True)
    if stream:   # one request already answered (as stream-json prints it, twice for one message) before it hangs
        msg = {"type": "assistant", "session_id": sid, "message": {"id": "msg_1", "model": "claude-sonnet", "usage": usage}}
        print(json.dumps(msg), flush=True)
        print(json.dumps(msg), flush=True)
    if os.environ.get("FAKE_TRANSCRIPT_OUT") and os.environ.get("CLAUDE_CONFIG_DIR"):
        # #818: the transcript has the message's early row (the stream's placeholder output) and its final row
        import re
        from datetime import datetime, timezone
        tx = (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
              / f"{sid}.jsonl")
        tx.parent.mkdir(parents=True, exist_ok=True)
        with open(tx, "a", encoding="utf-8", newline="") as fh:
            for out in (300, int(os.environ["FAKE_TRANSCRIPT_OUT"])):
                fh.write(json.dumps({"type": "assistant", "sessionId": sid, "timestamp": datetime.now(
                    timezone.utc).isoformat().replace("+00:00", "Z"), "message": {
                    "id": "msg_1", "model": "claude-sonnet", "usage": {**usage, "output_tokens": out}}}) + "\n")
    if os.environ.get("FAKE_CHILD_OUT") and os.environ.get("CLAUDE_CONFIG_DIR"):
        import re
        from datetime import datetime, timezone
        kid = (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
               / sid / "subagents" / "agent-1.jsonl")
        kid.parent.mkdir(parents=True, exist_ok=True)
        if os.environ["FAKE_CHILD_OUT"] == "unreadable":
            kid.mkdir()
        else:
            kid.write_text(json.dumps({"type": "assistant", "sessionId": sid, "timestamp": datetime.now(
                timezone.utc).isoformat().replace("+00:00", "Z"), "message": {"id": "kid_1", "model": os.environ.get("FAKE_CHILD_MODEL") or "claude-sonnet", "usage": {
                    **usage, "output_tokens": int(os.environ["FAKE_CHILD_OUT"])}}}) + "\n", encoding="utf-8", newline="")
    if mode == "vanish":    # ended from outside mid-run (#1214)
        sys.stdout.flush()
        os._exit(137)
    time.sleep(float(os.environ.get("FAKE_HANG_S") or 30))
if mode == "trickle":   # slow but alive: one event every FAKE_TRICKLE_EVERY s for FAKE_HANG_S s, then done
    end = time.time() + float(os.environ.get("FAKE_HANG_S") or 6)
    while time.time() < end:
        print(json.dumps({"type": "assistant", "session_id": sid, "message": {"id": "msg_t", "content": []}}), flush=True)
        time.sleep(float(os.environ.get("FAKE_TRICKLE_EVERY") or 1))
if mode == "gone" and resuming:     # the shape seen on a real resume of a session that no longer existed
    print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": sid,
                      "errors": [f"No conversation found with session ID: {sid}"],
                      "usage": {"input_tokens": 0, "output_tokens": 0}, "total_cost_usd": 0.0}))
    sys.exit(1)
if mode == "auth":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login",
                      "session_id": sid, "usage": {"input_tokens": 0, "output_tokens": 0}, "total_cost_usd": 0.0}))
    sys.exit(1)
if mode == "quota":
    if stream:
        print(json.dumps({"type": "rate_limit_event", "session_id": sid,
                          "rate_limit_info": {"status": "rejected", "resetsAt": int(os.environ.get("FAKE_RESETS") or 1798000000)}}))
    print(json.dumps({"type": "result", "subtype": "error", "is_error": True, "session_id": sid,
                      "result": "Claude usage limit reached. Your limit will reset at 6pm.",
                      "usage": {"input_tokens": 5, "output_tokens": 0}, "total_cost_usd": 0.0}))
    sys.exit(1)
# ccx runs the review alongside the check, so a reviewer that rewrites the file breaks the check's import.
for spec in filter(None, "" if "[ccx review" in prompt else os.environ.get("FAKE_WRITE", "").split(";")):   # "path=content;path2=content"
    path, _, content = spec.partition("=")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
from fake_marks import apply as _marks  # noqa: E402
status = "blocked" if _marks(prompt, sid) else "done"
model = argv[argv.index("--model") + 1] if "--model" in argv else ""
if model and model in os.environ.get("FAKE_UNSUPPORTED_CLAUDE", "").split(","):        # the service does not have it
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "session_id": sid,
                      "result": f"API Error: 404 model not found: {model}", "total_cost_usd": 0, "usage": {}}))
    sys.exit(1)
if mode == "blocked" or (mode == "blocked_then_done" and not resuming) or         model in (os.environ.get("FAKE_BLOCK_MODELS") or "").split(","):
    status = "blocked"
if mode == "failed":
    status = "failed"
split_if = os.environ.get("FAKE_SPLIT_IF")
if split_if and split_if in prompt:
    status = "blocked"
    os.environ["FAKE_SUMMARY"] = "SPLIT: too big"
res = {"status": status, "summary": os.environ.get("FAKE_SUMMARY") or f"fake claude {status}",
       "files_changed": [f for f in (os.environ.get("FAKE_CLAUDE_CHANGED") or "").split(";") if f],
       "commands_run": [], "verification": os.environ.get("FAKE_VERIFY", "not-run"), "open_questions": [],
       "next_step": os.environ.get("FAKE_NEXT_STEP", "") if split_if and split_if in prompt else ""}
from fake_discuss import answer as _discuss  # noqa: E402
res = _discuss(prompt, "claude", log) or res
from fake_test_review import answer as _test_review  # noqa: E402
res = _test_review(prompt) or res
if os.environ.get("FAKE_LIST"):                       # only then: scripts/walkthrough.py copies the fakes by name
    from fake_list import answer as _list  # noqa: E402
    res.update(_list(prompt, sid, resuming) or {})
from fake_receipt import receipt  # noqa: E402
res.update(receipt(prompt))
if "Actual test execution" in prompt and os.environ.get("FAKE_TEST_CONFIRM_BUDGET"):
    print(json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "session_id": sid,
                      "result": "Reached maximum budget ($0.05)", "total_cost_usd": 0.051,
                      "usage": {"input_tokens": 10, "output_tokens": 20}}))
    sys.exit(1)
if "[ccx review" in prompt:   # F1 reviewer: FAKE_REVIEW="issues,pass" = the answers of successive reviews
    seq = (os.environ.get("FAKE_REVIEW") or "pass").split(",")
    gate = os.environ.get("FAKE_REVIEW_GATE")   # #828: write <gate>.started, then wait (at most 20 s) for file <gate>
    if gate:
        open(gate + ".started", "w").close()
        _end = time.time() + 20
        while not os.path.exists(gate) and time.time() < _end:
            time.sleep(0.05)
    cf = os.path.join(os.path.dirname(log or "."), "fake-review-count")
    n = int(open(cf).read()) if os.path.exists(cf) else 0
    open(cf, "w").write(str(n + 1))
    v = seq[min(n, len(seq) - 1)]
    # it opens what it is told to open, unless FAKE_NOT_OPENED says what it answers ("" = not a word about it)
    seen = os.environ.get("FAKE_NOT_OPENED", "NOT OPENED: none") if "NOT OPENED: none" in prompt else ""
    res.update(status="done", summary=f"REVIEW: {v}" + (f"\n{seen}" if seen else ""),
               open_questions=[os.environ.get("FAKE_REVIEW_MUST") or "[must] a.py:3 — off by one in the loop"]
               if v == "issues" else [])
if stream and os.environ.get("FAKE_TOOL_INPUT"):
    # FAKE_TOOL_INPUT: {"name": ..., "input": {...}} JSON, one tool call as stream-json reports it (assistant tool_use)
    call = json.loads(os.environ["FAKE_TOOL_INPUT"])
    print(json.dumps({"type": "assistant", "session_id": sid, "message": {"id": "msg_tool", "content": [
        {"type": "tool_use", "id": "toolu_fake", "name": call.get("name", "Read"), "input": call.get("input", {})}]}}))
long_usage = {"input_tokens": 3000, "cache_creation_input_tokens": 490000, "cache_read_input_tokens": 0,
              "output_tokens": 12000, "cache_creation": {"ephemeral_1h_input_tokens": 490000,
                                                         "ephemeral_5m_input_tokens": 0}}
if stream and os.environ.get("FAKE_LONG_PROMPT"):
    # FAKE_LONG_PROMPT (#759): one haiku request whose prompt is over 100k tokens, as `--mcp` with many tools makes
    print(json.dumps({"type": "assistant", "session_id": sid, "message": {
        "id": "msg_long", "model": "claude-haiku-5-5", "usage": long_usage, "content": []}}))
denials = [{"tool_name": "Bash", "tool_use_id": f"t{i}", "tool_input": {"command": "cat a.py"}}
           for i in range(int(os.environ.get("FAKE_DENIALS") or 0))]     # FAKE_DENIALS: tool calls refused
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": sid,
                  **({"permission_denials": denials} if os.environ.get("FAKE_DENIALS") else {}),
                  # FAKE_MODEL_USAGE (#917): the result's per-model totals, as JSON
                  **({"modelUsage": json.loads(os.environ["FAKE_MODEL_USAGE"])} if os.environ.get("FAKE_MODEL_USAGE") else {}),
                  "result": json.dumps(res), "structured_output": res,
                  "total_cost_usd": 0.0004 if prompt == "Reply OK. Do not use tools." else 0.0123,
                  "usage": long_usage if os.environ.get("FAKE_LONG_PROMPT") else
                  {"input_tokens": 10, "cache_creation_input_tokens": 900,
                   "cache_read_input_tokens": 3000, "output_tokens": 200}}))
