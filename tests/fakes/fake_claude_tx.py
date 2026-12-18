"""Stand-in for `claude -p` whose stream and transcript disagree on output tokens, as the real CLI's do (#811).

Each call spends one plan from FAKE_TX_PLANS (JSON list, indexed by the call's number, kept in FAKE_TX_STATE):
  {"model": "claude-haiku-5-5", "requests": [{"id", "fresh", "write", "read", "out", "sidechain"?}]}
The STREAM carries every request as an `assistant` event with a placeholder `output_tokens` of 4 (the number the
real stream writes when a message starts); the TRANSCRIPT (<CLAUDE_CONFIG_DIR>/projects/<cwd slug>/<session>.jsonl)
gets one early partial row (output 4) and the final row (the real `out`) per request, stamped with the wall clock.
`result.modelUsage` / `total_cost_usd` carry the session's running totals (a resumed call reports the whole session),
`result.usage` the last request; a `cost-state` line with the running totals closes the call's transcript rows.
FAKE_TX_NO_TRANSCRIPT=1: write no transcript file (an ephemeral run, or one the archive moved).
FAKE_TX_SKEW=<n>: add n to the transcript's fresh input of every request (the two sides disagree: sum over total).
Hand-built shapes only; no real CLI is run.
"""
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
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

state_file = Path(os.environ["FAKE_TX_STATE"])
state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"calls": 0, "sessions": {}}
plans = json.loads(os.environ["FAKE_TX_PLANS"])
plan = plans[min(state["calls"], len(plans) - 1)]
state["calls"] += 1
sess = state["sessions"].setdefault(sid, {"cost": 0.0, "models": {}})
model = plan.get("model", "claude-haiku-5-5")
m = sess["models"].setdefault(model, {"inputTokens": 0, "outputTokens": 0, "cacheReadInputTokens": 0,
                                      "cacheCreationInputTokens": 0, "cacheCreationEphemeral1hInputTokens": 0})
for r in plan["requests"]:
    m["inputTokens"] += r["fresh"]
    m["outputTokens"] += r["out"]
    m["cacheReadInputTokens"] += r["read"]
    m["cacheCreationInputTokens"] += r["write"]
    m["cacheCreationEphemeral1hInputTokens"] += r["write"]
sess["cost"] += 0.01
state_file.write_text(json.dumps(state), encoding="utf-8", newline="")


def usage(r, out, fresh_extra=0):
    return {"input_tokens": r["fresh"] + fresh_extra, "cache_creation_input_tokens": r["write"],
            "cache_read_input_tokens": r["read"], "output_tokens": out,
            "cache_creation": {"ephemeral_1h_input_tokens": r["write"], "ephemeral_5m_input_tokens": 0}}


def row(r, out, fresh_extra=0):
    e = {"type": "assistant", "sessionId": sid, "isSidechain": bool(r.get("sidechain")),
         "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
         "message": {"id": r["id"], "model": model, "usage": usage(r, out, fresh_extra), "content": []}}
    return json.dumps(e)


root = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
root.mkdir(parents=True, exist_ok=True)
skew = int(os.environ.get("FAKE_TX_SKEW") or 0)
if not os.environ.get("FAKE_TX_NO_TRANSCRIPT"):
    with open(root / f"{sid}.jsonl", "a", encoding="utf-8", newline="") as fh:
        fh.write(json.dumps({"type": "user", "sessionId": sid, "message": {"content": "x"}}) + "\n")
        for r in plan["requests"]:
            fh.write(row(r, 4, skew) + "\n")           # the early row of a message
            fh.write(row(r, r["out"], skew) + "\n")    # the final row
        fh.write(json.dumps({"type": "cost-state", "sessionId": sid, "totalCostUSD": sess["cost"],
                             "modelUsage": sess["models"]}) + "\n")

print(json.dumps({"type": "system", "subtype": "init", "session_id": sid, "model": "fake"}), flush=True)
for r in plan["requests"]:
    print(json.dumps({"type": "assistant", "session_id": sid,
                      **({"parent_tool_use_id": "toolu_x"} if r.get("sidechain") else {}),
                      "message": {"id": r["id"], "model": model, "usage": usage(r, 4), "content": []}}), flush=True)
last = plan["requests"][-1]
res = {"status": "done", "summary": "fake", "files_changed": [], "commands_run": [], "verification": "not-run",
       "open_questions": [], "next_step": ""}
from fake_receipt import receipt  # noqa: E402
res.update(receipt(prompt))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": sid,
                  "result": json.dumps(res), "structured_output": res, "total_cost_usd": sess["cost"],
                  "usage": usage(last, last["out"]), "modelUsage": sess["models"]}), flush=True)
