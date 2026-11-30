"""No-network lead for the baseline arms (#629): an init event with the skills its arm would see, two requests with
different cache numbers, an optional ccx Bash call, a result. It logs what it was started with (argv, prompt, config
dir) and never reads a credential: the token variable is only checked by name.

The arm comes from the episode's repo folder name (`repo-<round>-<episode>-<arm>`). P4_FAKE_ROUTE_SKILLS (JSON list)
is what the ccxroute lead lists in its init event; self lists only Claude Code's own bundled skills.
"""
import json
import os
from pathlib import Path
import sys

argv = sys.argv[1:]
sid_flag = "--resume" if "--resume" in argv else "--session-id"
sid = argv[argv.index(sid_flag) + 1]
prompt = sys.stdin.read()
log = Path(os.environ["P4_FAKE_LOG"])
repo = Path.cwd()
arm = repo.name.rsplit("-", 1)[-1]
assert "HIDDEN_GRADE_SENTINEL" not in prompt, "grade leaked to lead"
bundled = ["update-config", "simplify"]
skills = bundled + (json.loads(os.environ.get("P4_FAKE_ROUTE_SKILLS", "[]")) if arm == "ccxroute" else [])
with log.open("a", encoding="utf-8", newline="") as f:
    f.write(json.dumps({"session": sid, "flag": sid_flag, "arm": arm, "argv": argv, "prompt": prompt,
                        "config_dir_set": bool(os.environ.get("CLAUDE_CONFIG_DIR")),
                        "token_name_seen": "CLAUDE_CODE_OAUTH_TOKEN" in os.environ}) + "\n")
print(json.dumps({"type": "system", "subtype": "init", "session_id": sid, "model": "fake", "mcp_servers": [],
                  "skills": skills, "slash_commands": [], "output_style": "default", "agents": [], "plugins": []}))
first = {"input_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 300, "output_tokens": 5}
second = {"input_tokens": 3, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 40, "output_tokens": 9}
content = []
if arm == "ccxroute" and os.environ.get("P4_FAKE_CCX_CALL"):
    content.append({"type": "tool_use", "id": "t1", "name": "Bash",
                    "input": {"command": 'python "/x/ccx.py" mem delta --as claude'}})
print(json.dumps({"type": "assistant", "message": {"id": sid + "-1", "usage": first, "content": content}}))
# a sub-agent's own message is not the lead's request
print(json.dumps({"type": "assistant", "parent_tool_use_id": "t1",
                  "message": {"id": sid + "-sub", "usage": {"input_tokens": 99, "output_tokens": 99}}}))
print(json.dumps({"type": "assistant", "message": {"id": sid + "-2", "usage": second, "content": []}}))
usage = {"input_tokens": 13, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 340, "output_tokens": 14}
model_usage = {"fake": {"inputTokens": 13, "outputTokens": 14, "cacheReadInputTokens": 300,
                         "cacheCreationInputTokens": 340, "costUSD": 0.1}}
print(json.dumps({"type": "result", "session_id": sid, "subtype": "success", "total_cost_usd": 0.1,
                  "modelUsage": model_usage, "usage": usage, "result": "done"}))
