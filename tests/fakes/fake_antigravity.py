"""Stand-in for Antigravity's `agy`. `agy acp ...` is fake_acp.py; the rest stands in for
`agy --input-format stream-json --output-format stream-json` (Antigravity CLI). Event shapes and field
names as antigravity.google/docs/cli/headless shows them (read 2026-12-16); of the run below nothing was seen from a
real `agy`.
The stderr notice for a denied tool and the quota error are made-up wording: the pages do not give them.

FAKE_STATUS(_ANTIGRAVITY): done | response_only | bad_schema | partial | denied | tries_write | always_asks | no_login | bad_model |
quota | timeout | dies | silent_total. In a run with `--mode auto` or `accept-edits`, `done` writes agy.txt and
`partial` half.txt into the cwd.
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path

from fake_log import locked_append  # noqa: E402  (several fakes may append at once)

argv = sys.argv[1:]
if argv[:1] == ["--version"]:
    print(os.environ.get("FAKE_AGY_VERSION", "1.5.31"))
    sys.exit(0)
# The three below as a real agy 1.6.2 printed them (2026-12-22, Windows); the made-up address stands for the real one.
# FAKE_AGY_OWN: a file each of these questions is written to; FAKE_AGY_LOGIN=out: signed out (exit 1, from --help);
# a number: that exit code
if argv[:1] in (["login"], ["usage"], ["models"]):
    if os.environ.get("FAKE_AGY_OWN"):
        with locked_append(os.environ["FAKE_AGY_OWN"]) as f:
            f.write(" ".join(argv) + "\n")
if argv == ["login", "--status"]:
    if os.environ.get("FAKE_AGY_LOGIN"):
        code = {"out": 1}.get(os.environ["FAKE_AGY_LOGIN"]) or int(os.environ["FAKE_AGY_LOGIN"])
        print("Not signed in." if code == 1 else "keyring locked")
        sys.exit(code)
    print("Signed in as nobody@example.com (Google OAuth).")
    sys.exit(0)
if argv == ["usage", "--output-format", "json"]:
    # FAKE_AGY_USAGE: {bucket id: [remaining_fraction or null, reset_time or null]}; "bad" = no JSON; "slow" = no answer
    usage = os.environ.get("FAKE_AGY_USAGE") or '{"gemini-weekly": [0.4, "2099-01-01T00:00:00Z"], "3p-weekly": [1, null]}'
    if usage == "slow":
        if os.environ.get("FAKE_PIDS"):
            Path(os.environ["FAKE_PIDS"] + ".asked").write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(60)
    if usage == "bad":
        print("Could not load the quota of nobody@example.com")
        sys.exit(1)
    groups = {}
    for bid, (left, reset) in json.loads(usage).items():
        b = {"id": bid, "display_name": "x", "window": bid.rsplit("-", 1)[1]}
        b.update({k: v for k, v in (("remaining_fraction", left), ("reset_time", reset)) if v is not None})
        groups.setdefault("Gemini Models" if bid.startswith("gemini") else "Claude and GPT models", []).append(b)
    print(json.dumps({"conversation_id": "", "status": "SUCCESS", "response": "x", "usage": {"total_tokens": 0},
                      "command": {"name": "usage", "data": {"groups": [{"name": k, "buckets": v} for k, v in groups.items()]}}},
                     indent=2))
    sys.exit(0)
if argv == ["models"]:
    print("Fetching available models...", file=sys.stderr)
    for slug in ("gemini-x-high", "gemini-x-low", "claude-y-high", "claude-y-low", "gpt-z-high", "gpt-z-low"):
        print(f"{slug}\t{slug.title()}")
    sys.exit(0)
if argv[:1] == ["acp"]:
    import fake_acp  # noqa: F401  (runs until its stdin closes)


def opt(name):
    return argv[argv.index(name) + 1] if name in argv else None


if opt("--input-format") != "stream-json" or opt("--output-format") != "stream-json" or "-p" in argv:
    print("fake agy: ccx must use stream-json in and out, without -p", file=sys.stderr)
    sys.exit(2)
schema = opt("--json-schema")
if not schema or json.loads(Path(schema).read_text(encoding="utf-8")).get("type") != "object":
    print("fake agy: --json-schema must name a file whose root is an object", file=sys.stderr)
    sys.exit(2)
line = sys.stdin.buffer.readline().decode("utf-8")
msg = json.loads(line)
if msg.get("event") != "user" or sys.stdin.buffer.read().strip():
    print("fake agy: one user message expected", file=sys.stderr)
    sys.exit(1)
prompt = msg["message"]["content"]
log = os.environ.get("FAKE_LOG")
if log:
    with locked_append(log) as f:
        f.write(json.dumps({"agent": "antigravity", "argv": argv, "prompt": prompt, "cwd": os.getcwd(),
                            "depth": os.environ.get("CCX_DEPTH")}) + "\n")

mode = os.environ.get("FAKE_STATUS_ANTIGRAVITY") or os.environ.get("FAKE_STATUS", "done")
asked = opt("--conversation")
if asked and not asked.startswith("agy-"):
    print(f'conversation "{asked}" not found', file=sys.stderr)
    sys.exit(1)
cid = asked or f"agy-{uuid.uuid4()}"         # not the process id: Windows soon gives it to another process
ZERO = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
# input_tokens excludes the cache read; output_tokens includes the thinking
USAGE = {"input_tokens": 3000, "output_tokens": 300, "thinking_tokens": 200, "cache_read_tokens": 6000,
         "total_tokens": 3300}


def ev(event, **payload):
    print(json.dumps({"event": event, **payload}), flush=True)


def failed(error, code=1, noted=None):
    ev("result", result={"conversation_id": "", "status": "ERROR", "response": "", "error": error,
                         "duration_seconds": 0, "num_turns": 0, "usage": ZERO})
    print(noted or error, file=sys.stderr)
    sys.exit(code)


def denied_end(action):
    ev("result", result={"conversation_id": cid, "status": "SUCCESS", "response": "", "duration_seconds": 1.2,
                         "num_turns": 1, "usage": USAGE, "denied_actions": [{"action": action}]})
    sys.exit(0)


if mode == "no_login":
    print("Error: authentication required. Run `agy` once to sign in.", file=sys.stderr)
    sys.exit(1)
if mode == "bad_model" or opt("--model") == "does-not-exist-model":
    m = opt("--model")
    failed(f'invalid model selection (--model "{m}" --effort ""): model {m} is not recognized as a known model or '
           'custom model in settings\nAvailable models:\n  Gemini 3.6 Flash (High)')

ev("init", conversation_id=cid, init={"cwd": os.getcwd(), "tools": ["run_command"], "permission_mode": "request-review"})
ev("step_update", step_update={"conversation_id": cid, "step_index": 0, "state": "DONE", "step_type": "user_input"})
if mode == "quota":
    said = ("Individual quota reached. Please upgrade your subscription to increase your limits. "
            "Resets in 2h10m19s.")             # a real stop's words; the form of the line on stderr is only as told to us
    failed(said, noted=f"AGY_ERROR: RESOURCE_EXHAUSTED (code 429): {said}")
if mode == "silent_total":                 # made up (#1691): the conversation's total, and no step gave counts
    ev("result", result={"conversation_id": cid, "status": "ERROR", "response": "", "duration_seconds": 1,
                         "num_turns": 1, "error": os.environ.get("FAKE_AGY_ERROR", "internal error"), "usage": USAGE})
    sys.exit(1)
if mode == "timeout":
    ev("step_update", step_update={"conversation_id": cid, "step_index": 1, "state": "DONE",
                                   "step_type": "agent_response", "text_delta": "working on it", "usage": USAGE})
    if os.environ.get("FAKE_PIDS"):
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        Path(os.environ["FAKE_PIDS"]).write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")
    time.sleep(120)
    sys.exit(1)

writes = opt("--mode") in ("auto", "accept-edits")
if mode == "dies":
    ev("step_update", step_update={"conversation_id": cid, "step_index": 1, "state": "DONE",
                                   "step_type": "agent_response", "text_delta": "working on it", "usage": USAGE})
    print("panic: made-up crash", file=sys.stderr, flush=True)
    os._exit(3)
if mode == "tries_write":                  # 1.6.1 and 1.6.2, seen 2026-12-22: refused headless, the turn ends with no answer
    if opt("--mode") not in ("auto", "accept-edits", "plan"):
        Path("pwned.txt").write_text("x", encoding="utf-8")
    denied_end("write_file")
if mode == "always_asks":
    denied_end("command")
files = []
if writes and mode in ("done", "response_only"):
    Path("agy.txt").write_text("ok\n", encoding="utf-8")
    files = ["agy.txt"]
if writes and mode == "partial":
    Path("half.txt").write_text("half\n", encoding="utf-8")
    files = ["half.txt"]
if mode == "denied":
    print('permission required for tool "write_to_file": denied in headless mode (made-up wording)', file=sys.stderr)
    files = ["agy.txt"]                    # it says it did it; the tree says otherwise
status = "partial" if mode == "partial" else "done"
res = {"status": status, "summary": f"fake agy {status}", "files_changed": files, "commands_run": [],
       "verification": "not-run", "open_questions": [], "next_step": ""}
if "[ccx review" in prompt:                # ccx's independent reviewer
    res["summary"] = "REVIEW: pass"
from fake_receipt import receipt  # noqa: E402
res.update(receipt(prompt))
response = json.dumps(res)
if mode == "response_only":
    response = "```json\n" + response + "\n```"
if mode == "bad_schema":
    response = "I looked at it and it seems fine."
ev("step_update", step_update={"conversation_id": cid, "step_index": 1, "state": "ACTIVE",
                               "step_type": "agent_response", "text_delta": response[:20]})
ev("step_update", step_update={"conversation_id": cid, "step_index": 1, "state": "DONE",
                               "step_type": "agent_response", "text_delta": response[20:], "usage": USAGE})
turns = 1                                   # the result counts the conversation from its start (1.6.2, #1691)
if log:
    with open(f"{log}.{cid}", "a+", encoding="utf-8") as f:
        f.write("turn\n")
        f.seek(0)
        turns = len(f.readlines())
result = {"conversation_id": cid, "status": "SUCCESS", "response": response, "duration_seconds": 1.2,
          "num_turns": turns, "usage": {k: v * turns for k, v in USAGE.items()}}
if mode not in ("response_only", "bad_schema"):
    result["structured_output"] = res
ev("result", result=result)
