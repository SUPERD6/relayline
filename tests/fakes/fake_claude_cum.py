"""Stand-in for `claude -p` that reports its WHOLE session's totals, as a resumed Claude Code session does (#817).

Each call spends one step from FAKE_CUM_STEPS (JSON list of {"fresh","write","read","out","cost","model"?}, indexed by
the call's number, kept in FAKE_CUM_STATE). The session's running totals (per model) and cost are kept in the same
file: `result.modelUsage` / `total_cost_usd` carry the running totals, `result.usage` only this call's request.
Like Claude Code it appends a `cost-state` line (the running totals after this call) to
<CLAUDE_CONFIG_DIR>/projects/<cwd slug>/<session>.jsonl, unless FAKE_CUM_STATE_LINE says otherwise:
  skip     write no cost-state line (a format change / a killed run)
  garbage  write a broken one
  any other value: that raw text is written as the line
FAKE_CUM_BLOCK_FIRST=1: a call that does not resume answers "blocked", so ccx retries on the same session.
FAKE_CUM_NO_MODELUSAGE=1: the result has no `modelUsage` (only `usage`, this call's request alone).
Hand-built shapes only; no real CLI is run.
"""
import json
import os
import re
import sys
import uuid
from pathlib import Path

argv = sys.argv[1:]
if argv[:1] == ["--version"]:
    print("2.1.316 (Claude Code, fake)")
    sys.exit(0)
if argv[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
    sys.exit(0)
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
prompt = sys.stdin.read() if "-p" in argv else ""
resuming = "--resume" in argv
sid = argv[argv.index("--resume") + 1] if resuming else str(uuid.uuid4())
model_arg = argv[argv.index("--model") + 1] if "--model" in argv else "sonnet"

state_file = Path(os.environ["FAKE_CUM_STATE"])
state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"calls": 0, "sessions": {}}
steps = json.loads(os.environ["FAKE_CUM_STEPS"])
step = steps[min(state["calls"], len(steps) - 1)]
state["calls"] += 1
sess = state["sessions"].setdefault(sid, {"cost": 0.0, "models": {}})
model = step.get("model") or f"claude-{model_arg}"
m = sess["models"].setdefault(model, {"inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 0,
                                      "cacheCreationInputTokens": 0, "cacheCreationEphemeral1hInputTokens": 0})
m["inputTokens"] += step["fresh"]
m["outputTokens"] += step["out"]
m["cacheReadInputTokens"] += step["read"]
m["cacheCreationInputTokens"] += step["write"]
m["cacheCreationEphemeral1hInputTokens"] += step["write"]
sess["cost"] += step["cost"]
state_file.write_text(json.dumps(state), encoding="utf-8", newline="")

root = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
root.mkdir(parents=True, exist_ok=True)
how = os.environ.get("FAKE_CUM_STATE_LINE", "")
line = {"type": "cost-state", "sessionId": sid, "totalCostUSD": sess["cost"], "modelUsage": sess["models"]}
with open(root / f"{sid}.jsonl", "a", encoding="utf-8", newline="") as fh:
    fh.write(json.dumps({"type": "user", "sessionId": sid, "message": {"content": "x"}}) + "\n")
    if how == "garbage":
        fh.write('{"type": "cost-state", "totalCostUSD": \n')
    elif how and how != "skip":
        fh.write(how + "\n")
    elif not how:
        fh.write(json.dumps(line) + "\n")

print(json.dumps({"type": "system", "subtype": "init", "session_id": sid, "model": "fake"}), flush=True)
res = {"status": "blocked" if os.environ.get("FAKE_CUM_BLOCK_FIRST") and not resuming else "done", "summary": "fake", "files_changed": [], "commands_run": [], "verification": "not-run",
       "open_questions": [], "next_step": ""}
from fake_receipt import receipt  # noqa: E402
res.update(receipt(prompt))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": sid,
                  "result": json.dumps(res), "structured_output": res, "total_cost_usd": sess["cost"],
                  "usage": {"input_tokens": step["fresh"], "cache_creation_input_tokens": step["write"],
                            "cache_read_input_tokens": step["read"], "output_tokens": step["out"],
                            "cache_creation": {"ephemeral_1h_input_tokens": step["write"],
                                               "ephemeral_5m_input_tokens": 0}},
                  **({} if os.environ.get("FAKE_CUM_NO_MODELUSAGE") else {"modelUsage": sess["models"]})}), flush=True)
