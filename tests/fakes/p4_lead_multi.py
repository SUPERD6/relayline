"""Long-session lead that prints two `result` events per invocation (a background command ended and the CLI took a
second turn, #662). The first result's verdict comes from the environment; the second is always a clean success.
Counters are consistent (usage per turn, cost and modelUsage cumulative), so the cost check passes and only the
verdict handling is under test (#770)."""
import json
import os
import sys

argv = sys.argv[1:]
sid = argv[argv.index("--resume" if "--resume" in argv else "--session-id") + 1]
sys.stdin.read()
first = {"type": "result", "session_id": sid, "subtype": os.environ["P4_FAKE_FIRST_SUBTYPE"],
         "is_error": os.environ.get("P4_FAKE_FIRST_IS_ERROR") == "1", "result": os.environ.get("P4_FAKE_FIRST_TEXT", ""),
         "total_cost_usd": 0.1, "usage": {"input_tokens": 10, "output_tokens": 8, "cache_read_input_tokens": 100,
                                          "cache_creation_input_tokens": 5},
         "modelUsage": {"m": {"inputTokens": 10, "outputTokens": 8, "cacheReadInputTokens": 100,
                              "cacheCreationInputTokens": 5}}}
second = {"type": "result", "session_id": sid, "subtype": "success", "is_error": False, "result": "DONE: fake",
          "total_cost_usd": 0.15, "usage": {"input_tokens": 2, "output_tokens": 4, "cache_read_input_tokens": 20,
                                            "cache_creation_input_tokens": 1},
          "modelUsage": {"m": {"inputTokens": 12, "outputTokens": 12, "cacheReadInputTokens": 120,
                               "cacheCreationInputTokens": 6}}}
print(json.dumps(first))
print(json.dumps(second))
if os.environ.get("P4_FAKE_CUT") == "1":      # the stream goes on after the last result: a turn was cut off
    print(json.dumps({"type": "assistant", "parent_tool_use_id": None, "message": {"id": "cut", "usage": {}}}))
sys.exit(int(os.environ.get("P4_FAKE_RC", "0")))
