"""Stand-in for `codex exec` used by tests. Mimics codex-cli 0.163 JSONL events.

FAKE_STATUS: done | blocked | blocked_then_done | policy_then_done | policy | env | env_uac |
             cmd_1223_then_done | auth | blocked_then_auth | quota | quota_real | quota_after_work | hang | vanish | api_error
FAKE_LOG:    file to append argv (json) for assertions
FAKE_QUESTION: the open question a run that is not done asks (default "need X")
"""
import json
import os
import sys
import time
import uuid
from fake_log import locked_append  # noqa: E402  (several fakes may append at once)

argv = sys.argv[1:]
if argv == ["app-server"]:
    # Shapes as codex-cli 0.177.3 / 0.179.0 gave them (2026-12-22). FAKE_CODEX_LIMITS: the rateLimits object;
    # without it the answer is the error of a logged-out CLI. Stays up until its input ends, as the real one does.
    for line in sys.stdin:
        m = json.loads(line)
        if m.get("method") == "initialize":
            print(json.dumps({"id": m["id"], "result": {"userAgent": "fake", "codexHome": "x"}}), flush=True)
            print(json.dumps({"method": "remoteControl/status/changed", "params": {"status": "disabled"}}), flush=True)
        elif m.get("method") == "model/list":     # FAKE_CODEX_MODELS: one a line, a leading "-" = hidden, "+" = next page
            pages = os.environ.get("FAKE_CODEX_MODELS", "").split("\n+\n")
            at = int(m["params"].get("cursor") or 0)
            print(json.dumps({"id": m["id"], "result": {
                "nextCursor": str(at + 1) if at + 1 < len(pages) else None, "data": [
                    {"id": x.lstrip("-"), "model": x.lstrip("-"), "displayName": x, "hidden": x.startswith("-")}
                    for x in pages[at].split("\n") if x]}}), flush=True)
        elif m.get("method") == "account/rateLimits/read":
            limits = os.environ.get("FAKE_CODEX_LIMITS")
            print(json.dumps({"id": m["id"], "result": {"rateLimits": {"planType": "secret-plan", "accountId": "secret-id",
                                                                       **json.loads(limits)}}} if limits else
                             {"id": m["id"], "error": {"code": -32600, "message":
                              "codex account authentication required to read rate limits"}}), flush=True)
    sys.exit(0)
# ccx.runners.execute writes UTF-8 bytes, independent of the Python fake's
# locale (Windows pipes otherwise default to cp936 on a Chinese installation).
# runpy wrappers may provide already-decoded io.StringIO instead of a byte pipe.
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
prompt = sys.stdin.read()
if os.environ.get("FAKE_QUOTA_CODEX"):
    from datetime import datetime, timezone
    from pathlib import Path
    now = datetime.now(timezone.utc)
    f = Path(os.environ["CODEX_HOME"]) / "sessions" / now.strftime("%Y/%m/%d") / "rollout-quota-fake.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"timestamp": now.isoformat(), "type": "event_msg", "payload": {
        "type": "token_count", "rate_limits": json.loads(os.environ["FAKE_QUOTA_CODEX"])}}) + "\n",
        encoding="utf-8")
if argv[:1] == ["--version"]:
    print(os.environ.get("FAKE_CODEX_VERSION", "codex-cli 0.163.0 (fake)")); sys.exit(0)
log = os.environ.get("FAKE_LOG")
if log:
    with locked_append(log) as f:
        f.write(json.dumps({"agent": "codex", "argv": argv, "prompt": prompt,
                            "depth": os.environ.get("CCX_DEPTH"),
                            "codex_homes": [os.environ.get("CODEX_HOME"), os.environ.get("CODEX_SQLITE_HOME")],  # #1187
                            "deepseek_key": os.environ.get("DEEPSEEK_API_KEY"),
                            "credential_vars": [k for k in os.environ if k.endswith(("_API_KEY", "_AUTH_TOKEN", "_BASE_URL"))],
                            # names only, of the test's own fake values (#907)
                            "fake_vars": sorted(k for k, v in os.environ.items() if v.startswith("fake-")),
                            "openai_key": bool(os.environ.get("OPENAI_API_KEY"))}) + "\n")

if argv[:1] == ["mcp"] and "CODEX_HOME" in os.environ:     # config.toml as codex-cli 0.180.0 writes it (checked 2026-12-26):
    import re                                               # LF for the whole file, `remove` ends with 0 for a name it lacks and takes comments above
    from pathlib import Path
    f = Path(os.environ["CODEX_HOME"]) / "config.toml"
    text = f.read_text(encoding="utf-8") if f.exists() else ""
    name = argv[2]
    if argv[1] == "add":
        cmd = argv[argv.index("--") + 1:]
        text += f'\n[mcp_servers.{name}]\ncommand = {json.dumps(cmd[0])}\n' + (f"args = {json.dumps(cmd[1:])}\n" if cmd[1:] else "")
    elif argv[1] == "remove":
        text = re.sub(rf"\n(?:#.*\n|\n)*\[mcp_servers\.{re.escape(name)}\]\n(?:(?!\[|#).*\n)*", "\n", text)
    f.write_text(text, encoding="utf-8", newline="")
    sys.exit(0)

if argv[:2] == ["login", "status"]:
    # FAKE_CODEX_LOGIN: what `codex login status` prints instead (exit 1 when it says "Not logged in")
    out = os.environ.get("FAKE_CODEX_LOGIN") or "Logged in using ChatGPT"
    print(out); sys.exit(1 if "not logged in" in out.lower() else 0)
if argv[:2] == ["plugin", "marketplace"]:
    # The error texts below are illustrative (not recorded from a real run); the code only looks at the exit code.
    # FAKE_PLUGIN=nopin: the tag is not on the remote, so a source pinned with `@vX.Y.Z` fails (the unpinned one works)
    if os.environ.get("FAKE_PLUGIN") == "nopin" and any("@v" in a for a in argv):
        print("error: pathspec 'v0.0.0' did not match any file(s) known to git", file=sys.stderr); sys.exit(1)
    # FAKE_PLUGIN=exists: a relayline marketplace was added earlier without a tag; a pinned add is refused
    if os.environ.get("FAKE_PLUGIN") == "exists" and any("@v" in a for a in argv):
        print("Error: marketplace 'relayline' is already added from a different source", file=sys.stderr); sys.exit(1)
    if os.environ.get("FAKE_PLUGIN") == "nopin":     # the marketplace exists only once an add worked
        from pathlib import Path
        (Path(os.environ["CODEX_HOME"]) / "marketplace-added").write_text("1", encoding="utf-8")
    sys.exit(0)
if argv[:2] == ["plugin", "add"]:
    # FAKE_PLUGIN=fail: the install fails (exit 1); otherwise the plugin is enabled in config.toml
    if os.environ.get("FAKE_PLUGIN") == "fail":
        print("Error: could not reach github.com", file=sys.stderr); sys.exit(1)
    from pathlib import Path
    if os.environ.get("FAKE_PLUGIN") == "nopin" and not (Path(os.environ["CODEX_HOME"]) / "marketplace-added").exists():
        print("Error: marketplace 'relayline' not found", file=sys.stderr); sys.exit(1)
    (Path(os.environ["CODEX_HOME"]) / "config.toml").write_text(
        '[plugins."relayline@relayline"]\nenabled = true\n', encoding="utf-8")
    print("installed, enabled"); sys.exit(0)
if argv[:1] == ["agents"]:
    print("thread-123  running  my desktop session"); sys.exit(0)
if argv[:1] in (["archive"], ["unarchive"]):
    print(argv[0] + "d " + argv[1]); sys.exit(0)
if argv[:1] == ["queue"]:
    print("queued for " + argv[argv.index("--thread") + 1]); sys.exit(0)

mode = os.environ.get("FAKE_STATUS_CODEX") or os.environ.get("FAKE_STATUS", "done")
resuming = argv[:2] == ["exec", "resume"]

if os.environ.get("FAKE_TMP_ROOT"):
    # Model the sandbox's allowed temp root without relying on this machine's ACLs.
    from pathlib import Path
    values = [os.environ.get(k, "") for k in ("TMP", "TEMP", "TMPDIR")]
    allowed = Path.cwd() if os.environ["FAKE_TMP_ROOT"] == "cwd" else Path(os.environ["FAKE_TMP_ROOT"]).resolve()
    try:
        assert len(set(values)) == 1 and values[0]
        temp = Path(values[0]).resolve()
        temp.relative_to(allowed)
        assert temp.is_dir()
    except (AssertionError, ValueError):
        print(json.dumps({"type": "error", "message": "temporary directory outside allowed root: WinError 5"}))
        sys.exit(1)
    if log:
        with locked_append(log) as f:
            f.write(json.dumps({"tmp_check": values, "resuming": resuming, "cwd": os.getcwd()}) + "\n")
tid = argv[2] if resuming else str(uuid.uuid4())
out_file = argv[argv.index("-o") + 1] if "-o" in argv else None

if not os.environ.get("FAKE_NO_THREAD"):      # FAKE_NO_THREAD: a run that never says its session id
    print(json.dumps({"type": "thread.started", "thread_id": tid}), flush=True)
print(json.dumps({"type": "turn.started"}), flush=True)
if mode == "vanish":    # ended from outside mid-run (#1214), before anything reached its session file
    os._exit(137)
if mode == "offline":    # as codex-cli 0.164.0 and 0.180.0 with no network (2026-12-24): it says so and never ends
    for _ in range(int(float(os.environ.get("FAKE_HANG_S") or 30) * 5)):
        print(json.dumps({"type": "error", "message": "Reconnecting... waiting for network (Connection failed: error "
                                                      "sending request)"}), flush=True)
        time.sleep(0.2)
    sys.exit(1)
if mode == "api_error":  # the service answered the first request with an error at once: nothing spent (#1240)
    print(json.dumps({"type": "error", "message": "unexpected status 400 Bad Request: malformed request"}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "unexpected status 400 Bad Request: malformed request"}}))
    sys.exit(1)
model = argv[argv.index("-m") + 1] if "-m" in argv else ""
if os.environ.get("FAKE_TURN_MODEL"):
    # #917: the session file's turn_context for this turn, as codex-cli writes it (appended on a resume)
    from datetime import datetime, timezone
    from pathlib import Path
    now = datetime.now(timezone.utc)
    f = Path(os.environ["CODEX_HOME"]) / "sessions" / now.strftime("%Y/%m/%d") / f"rollout-x-{tid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": now.isoformat(), "type": "turn_context",
                             "payload": {"model": os.environ["FAKE_TURN_MODEL"]}}) + "\n")
if model and model in os.environ.get("FAKE_UNSUPPORTED", "").split(","):
    print(json.dumps({"type": "error", "message": json.dumps({"type": "error", "status": 400, "error": {
        "type": "invalid_request_error",
        "message": f"The '{model}' model is not supported when using Codex with a ChatGPT account."}})}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "unsupported model"}}))
    sys.exit(1)
if mode.startswith("quota") and os.environ.get("FAKE_USED") and "[ccx review" not in prompt:
    # requests it finished before the limit: only its session file has them (turn.failed names no usage)
    from datetime import datetime, timezone
    d = os.path.join(os.environ["CODEX_HOME"], "sessions", time.strftime("%Y/%m/%d"))
    os.makedirs(d, exist_ok=True)
    used_out = "completion_tokens" if os.environ.get("FAKE_USAGE_RENAMED") else "output_tokens"
    with open(os.path.join(d, f"rollout-{time.strftime('%Y-%m-%dT%H-%M-%S')}-{tid}.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "type": "event_msg", "payload": {
            "type": "token_count", "info": {"total_token_usage": {"input_tokens": int(os.environ["FAKE_USED"]),
                                                                  "cached_input_tokens": 0, used_out: 0}}}}) + "\n")
if mode == "quota_real":
    # Wording of a real usage-limit refusal (ChatGPT account, codex-cli 0.164.0, 2026-11-25, from the CLI's own log;
    # reset time made up). The JSON envelope around it is NOT captured: shape taken from the docs, Unknown (#525).
    text = "You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits or try again at Dec 2nd, 2026 8:09 AM."
    print(json.dumps({"type": "error", "message": text}))
    print(json.dumps({"type": "turn.failed", "error": {"message": text}}))
    sys.exit(1)
if mode == "quota":
    print(json.dumps({"type": "error", "message": "429 Too Many Requests: usage limit reached, try again at 18:00"}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}))
    sys.exit(1)
# #1564: a release that calls a usage field something else, in the sub-agents' own session files only
LIVE_OUTPUT = "completion_tokens" if os.environ.get("FAKE_USAGE_RENAMED") else "output_tokens"    # its own, at work
CHILD_OUTPUT = "completion_tokens" if os.environ.get("FAKE_CHILD_RENAMED") else "output_tokens"
if os.environ.get("FAKE_BIG_CHILD") and os.environ.get("CODEX_HOME"):
    # a runaway multi_agent child: lots of tokens straight away (for the spend watchdog)
    d = os.path.join(os.environ["CODEX_HOME"], "sessions", "2026", "10", "24")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"rollout-x-{tid}-big.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "session_meta", "payload": {"id": f"{tid}-big", "source": {
            "subagent": {"thread_spawn": {"parent_thread_id": tid}}}}}) + "\n")
        fh.write(json.dumps({"type": "event_msg", "timestamp": "2026-10-24T00:00:01Z", "payload": {
            "type": "token_count", "info": {"total_token_usage": {"input_tokens": 50_000_000, "cached_input_tokens": 0,
                                                                  CHILD_OUTPUT: 1_000_000}}}}) + "\n")
if os.environ.get("FAKE_PID"):         # file to write this process's own pid (a tree check finds it)
    with open(os.environ["FAKE_PID"], "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
if os.environ.get("FAKE_GRANDCHILD"):
    # a tool process of its own (as a .cmd shim's real CLI, or a shell command): `ccx stop` must end it too
    import subprocess
    gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(os.environ["FAKE_GRANDCHILD"], "w", encoding="utf-8") as fh:
        fh.write(str(gc.pid))
total_file = os.path.join(os.path.dirname(log), f"codex-total-{tid}.json") if log else ""
spent = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
if os.path.exists(total_file):
    with open(total_file, encoding="utf-8") as fh:
        spent = json.load(fh)


def session_total(**more):
    """Like codex-cli 0.164: what a session used is one running total, which goes on when it is resumed."""
    spent.update({k: spent[k] + v for k, v in more.items()})
    if total_file:                      # in one step: it can be ended at any moment
        with open(f"{total_file}.{os.getpid()}", "w", encoding="utf-8") as fh:
            json.dump(spent, fh)
        os.replace(f"{total_file}.{os.getpid()}", total_file)
    return dict(spent)


if mode == "hang":
    from datetime import datetime, timezone
    if os.environ.get("FAKE_WRITE_FIRST"):         # "path=content": what it changed before it hangs
        first, _, text = os.environ["FAKE_WRITE_FIRST"].partition("=")
        with open(first, "w", encoding="utf-8") as fh:
            fh.write(text)
    # FAKE_HANG_S: how long; with CODEX_HOME its session file grows every 2 s, like a live Codex (for ccx ui)
    end = time.time() + float(os.environ.get("FAKE_HANG_S") or 30)
    live = os.path.join(os.environ["CODEX_HOME"], "sessions", time.strftime("%Y/%m/%d"),
                        f"rollout-{time.strftime('%Y-%m-%dT%H-%M-%S')}-{tid}.jsonl") if os.environ.get("CODEX_HOME") and "--ephemeral" not in argv else None
    n = 0
    while time.time() < end:
        if live:
            n += 1
            os.makedirs(os.path.dirname(live), exist_ok=True)
            with locked_append(live) as fh:
                if n == 1:              # a headless run's session file, as codex exec writes it
                    fh.write(json.dumps({"type": "session_meta", "payload": {"id": tid, "originator": "codex_exec"}}) + "\n")
                # The first reading can be the only one before a stop. Keep it after the fractional start time.
                stamp = datetime.fromtimestamp(time.time(), timezone.utc).isoformat()
                if os.environ.get("FAKE_RECORDS"):
                    # codex-cli 0.164: a token_usage_record per request; no token_count until the turn gets further
                    fh.write(json.dumps({"timestamp": stamp,
                                         "type": "token_usage_record", "payload": {"thread_id": tid, "usage": {
                                             "input_tokens": 19245, "cached_input_tokens": 0,
                                             "output_tokens": 207}}}) + "\n")
                else:
                    so_far = session_total(input_tokens=3000, cached_input_tokens=1000, output_tokens=120)
                    so_far[LIVE_OUTPUT] = so_far.pop("output_tokens")
                    fh.write(json.dumps({"timestamp": stamp, "type": "event_msg", "payload": {
                        "type": "token_count", "info": {"total_token_usage": so_far}}}) + "\n")
        time.sleep(min(2.0, max(0.0, end - time.time())))
if mode == "blocked_then_auth":     # a blocked result is out, then the login fails (FAKE_QUESTION asks)
    print(json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": json.dumps({
        "status": "blocked", "summary": "half way", "files_changed": [], "commands_run": [], "verification": "not-run",
        "open_questions": [os.environ.get("FAKE_QUESTION", "need X")], "next_step": ""})}}))
    print(json.dumps({"type": "error", "message": "unexpected status 401 Unauthorized"}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "401 Unauthorized"}}))
    sys.exit(1)
if mode == "auth":
    print(json.dumps({"type": "error", "message": "unexpected status 401 Unauthorized"}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "401 Unauthorized"}}))
    sys.exit(1)

# ccx runs the review alongside the check, so a reviewer that rewrites the file breaks the check's import.
_writes = "" if "[ccx review" in prompt else (os.environ.get("FAKE_WRITE_RESUMED") if resuming else None) or os.environ.get("FAKE_WRITE_CODEX") or os.environ.get("FAKE_WRITE", "")
# opt-in: a read-only run (a plan stage) writes nothing, as the real sandbox would not let it
if os.environ.get("FAKE_READONLY_NOWRITE") and any('sandbox_mode="read-only"' in a for a in argv):
    _writes = ""
for spec in filter(None, _writes.split(";")):   # "path=content;path2=content"
    path, _, content = spec.partition("=")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
for path in filter(None, "" if "[ccx review" in prompt else os.environ.get("FAKE_STAGE", "").split(";")):   # files the builder `git add`s
    import subprocess
    subprocess.run(["git", "-c", "core.autocrlf=false", "add", "--", path], check=True)
for path in filter(None, "" if "[ccx review" in prompt else os.environ.get("FAKE_DELETE", "").split(";")):   # files the builder deletes
    os.remove(path)
for path in filter(None, "" if "[ccx review" in prompt else os.environ.get("FAKE_PIPE", "").split(";")):   # files the builder replaces by a named pipe
    os.remove(path)
    os.mkfifo(path)
if os.environ.get("FAKE_TOUCH") and "[ccx review" not in prompt:         # a change of its own on every call: a new file in its working folder
    with open(f"fake-{tid}-{time.time_ns()}.txt", "w", encoding="utf-8") as fh:
        fh.write("touched\n")
if os.environ.get("FAKE_COMMIT") and "[ccx review" not in prompt:        # the builder commits its own work (FAKE_COMMIT = the commit message)
    import subprocess
    g = ["git", "-c", "user.name=fake", "-c", "user.email=fake@fake"]
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-qm", os.environ["FAKE_COMMIT"]], check=True)
from fake_marks import apply as _marks  # noqa: E402
_fail_piece = _marks(prompt, tid)
if mode == "quota_after_work" and "[ccx review" not in prompt:     # the files are written, then the limit hits
    print(json.dumps({"type": "error", "message": "429 Too Many Requests: usage limit reached, try again at 18:00"}))
    print(json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}))
    sys.exit(1)
status = "blocked" if _fail_piece else "done"
if mode == "partial":
    status = "partial"
if mode == "blocked" or (mode == "blocked_then_done" and not resuming):
    status = "blocked"
if mode == "env":     # Codex's Windows sandbox helper could not start (2026-10-29 walkthrough, codex-cli 0.164)
    status = "blocked"
    print("ERROR codex_core::exec: orchestrator_helper_launch_canceled: ShellExecuteExW failed to launch setup "
          "helper: 1223", file=sys.stderr)
UAC_LINE = ("Failed to create unified exec process: orchestrator_helper_launch_canceled: ShellExecuteExW failed to "
            "launch setup helper: 1223")
if mode == "env_uac":
    # codex-cli 0.164.0 on Windows, 2026-10-31 eval pg1 (the elevated sandbox account's prompt cancelled): every
    # shell command fails before it starts; the router's stderr line wraps the launcher's error in Rejected(...)
    status = "blocked"
    cmd = "\"powershell.exe\" -Command 'Get-Content -Encoding UTF8 two_bucket.py'"
    print(json.dumps({"type": "item.completed", "item": {"id": "c1", "type": "command_execution", "command": cmd,
                                                         "aggregated_output": UAC_LINE, "exit_code": -1,
                                                         "status": "failed"}}))
    print('2026-10-31T14:45:29.121877Z ERROR codex_core::tools::router: error=exec_command failed: CreateProcess '
          '{ message: "Rejected(\\"' + UAC_LINE + '\\")" }', file=sys.stderr)
if mode == "cmd_1223_then_done" and not resuming:
    # the model's own command failed and printed 1223 (its output, on stdout), and the router logged that program
    # as one that could not start: the task's problem, not the machine's; it still climbs
    status = "blocked"
    print(json.dumps({"type": "item.completed", "item": {"id": "c1", "type": "command_execution",
                                                         "command": "installer.exe /quiet",
                                                         "aggregated_output": "Windows error 1223: ShellExecuteExW "
                                                         "failed to launch setup helper",
                                                         "exit_code": 1, "status": "failed"}}))
    print('ERROR codex_core::tools::router: error=exec_command failed: CreateProcess { message: "program not '
          'found: rg" }', file=sys.stderr)
if os.environ.get("FAKE_DENIED_READ"):
    # codex-cli 0.164.0, elevated Windows sandbox with a deny entry (2026-11-16): the read fails with the ACL's message
    print(json.dumps({"type": "item.completed", "item": {"id": "c2", "type": "command_execution",
                                                         "command": "\"powershell.exe\" -Command 'Get-Content .env'",
                                                         "aggregated_output": "Get-Content : Access is denied.",
                                                         "exit_code": 1, "status": "failed"}}))
if mode == "policy" or (mode == "policy_then_done" and not resuming):   # as codex-cli 0.164 on Windows
    status = "blocked"
    print('ERROR codex_core::tools::router: error=exec_command failed: CreateProcess { message: "Rejected('
          '\\"`powershell.exe -Command \'Get-Content README.md\'` rejected: blocked by policy\\")" }',
          file=sys.stderr)
res = {"status": status, "summary": os.environ.get("FAKE_SUMMARY") or f"fake codex {status}", "files_changed": (os.environ.get("FAKE_FILES_CHANGED") or "a.py").split(";") if status == "done" else [],
       "commands_run": ["pytest -q"], "verification": "pytest -q passed" if status == "done" else "not-run",
       "open_questions": [] if status == "done" else [os.environ.get("FAKE_QUESTION", "need X")], "next_step": ""}
from fake_discuss import answer as _discuss  # noqa: E402
res = _discuss(prompt, "codex", log) or res
from fake_test_review import answer as _test_review  # noqa: E402
res = _test_review(prompt) or res
from fake_receipt import receipt  # noqa: E402
res.update(receipt(prompt))
print(json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": json.dumps(res)}}))
usage = session_total(input_tokens=1200, cached_input_tokens=800, output_tokens=150)
if os.environ.get("FAKE_CHILD") and os.environ.get("CODEX_HOME"):
    # like codex-cli 0.164 multi_agent: the child is its own session (source.subagent.thread_spawn.parent_thread_id)
    # and its tokens are NOT in the parent's turn.completed. Each call adds 500 in / 100 cached / 20 out to it.
    d = os.path.join(os.environ["CODEX_HOME"], "sessions", "2026", "10", "24")
    os.makedirs(d, exist_ok=True)
    cf = os.path.join(d, f"rollout-x-{tid}-child.jsonl")
    n = 1
    if os.path.exists(cf):
        with open(cf, encoding="utf-8") as fh:
            n = sum(1 for line in fh if '"token_count"' in line) + 1
    meta = {"type": "session_meta", "payload": {"id": f"{tid}-child", "originator": "codex_exec",
            "source": {"subagent": {"thread_spawn": {"parent_thread_id": tid}}}}}
    rows = [meta] + [{"type": "event_msg", "timestamp": "2026-10-24T00:00:0%dZ" % i, "payload": {
        "type": "token_count", "info": {"total_token_usage": {"input_tokens": 500 * i, "cached_input_tokens": 100 * i,
                                                              CHILD_OUTPUT: 20 * i}}}} for i in range(1, n + 1)]
    with open(cf, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
if os.environ.get("FAKE_USAGE_RENAMED"):     # #1564: a release that calls a usage field something else
    usage["completion_tokens"] = usage.pop("output_tokens")
print(json.dumps({"type": "turn.completed", "usage": usage}))
if out_file:
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(res))
if os.environ.get("FAKE_STOP_AT_END"):
    # `ccx stop` arriving just as the sub-agent finished ("lock": and closing the run, as if its ccx were gone)
    rd = os.path.join(os.environ["CCX_HUB"], "ccx", "runs", os.environ["CCX_PARENT_RUN"])
    with open(os.path.join(rd, "stop.request"), "w", encoding="utf-8") as fh:
        fh.write("{}")
    if os.environ["FAKE_STOP_AT_END"] == "lock":
        with open(os.path.join(rd, "final.lock"), "w", encoding="utf-8") as fh:
            fh.write('{"by": "ccx stop"}')
if os.environ.get("FAKE_COMMAND_OUTPUT") is not None:
    # FAKE_COMMAND_OUTPUT: a shell command it ran, as codex-cli 0.164 exec --json reports one (item.completed,
    # command_execution, aggregated_output = this text); for the eval's Codex canary. Unset: no command event at all.
    output, cmd, code = os.environ["FAKE_COMMAND_OUTPUT"], 'python -c "print(760761*2)"', 0
    if "python ccx_tmp_canary.py" in prompt:
        import subprocess
        cmd = "python ccx_tmp_canary.py"
        if os.environ.get("FAKE_TMP_PROBE") == "fail":
            output += "\nPermissionError: [WinError 5] Access is denied\n"
            code = 1
        elif os.environ.get("FAKE_TMP_PROBE") != "missing":
            probe = subprocess.run([sys.executable, "ccx_tmp_canary.py"], capture_output=True, text=True,
                                   encoding="utf-8", timeout=10)
            code = probe.returncode
            # Keep FAKE_COMMAND_OUTPUT's meaning: a wrong arithmetic result is still wrong.
            output += "\n" + "\n".join(x for x in probe.stdout.splitlines() if x.startswith("TMP_RW_"))
            output += probe.stderr
    print(json.dumps({"type": "item.completed", "item": {
        "id": "c1", "type": "command_execution", "command": cmd,
        "aggregated_output": output, "exit_code": code, "status": "completed" if code == 0 else "failed"}}))
for i, cmd in enumerate(filter(None, (os.environ.get("FAKE_COMMANDS") or "").split("\n"))):
    # FAKE_COMMANDS: newline-separated shell commands it ran, one command_execution item each (no output)
    print(json.dumps({"type": "item.completed", "item": {"id": f"fc{i}", "type": "command_execution", "command": cmd,
                                                         "aggregated_output": "", "exit_code": 0,
                                                         "status": "completed"}}))
if os.environ.get("FAKE_ERROR_EVENT"):       # an `error` event with this message (the run still ends normally)
    print(json.dumps({"type": "error", "message": os.environ["FAKE_ERROR_EVENT"]}))
if os.environ.get("FAKE_ERROR_ITEM"):        # an item.completed of type error with this message
    print(json.dumps({"type": "item.completed", "item": {"id": "e1", "type": "error",
                                                         "message": os.environ["FAKE_ERROR_ITEM"]}}))
if os.environ.get("FAKE_EXIT"):              # the exit code, after everything above was printed
    sys.exit(int(os.environ["FAKE_EXIT"]))
