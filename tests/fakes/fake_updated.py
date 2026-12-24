"""Claude Code after an update, for ccx's self-check: it talks to the service at ANTHROPIC_BASE_URL and does what that
asks. How it behaves is the word in the file `behave` next to it (the self-check hands on no variable of the test):
fine | badflag | newformat | leaks | blind | dumb | deprecated | hang | crash | once (badflag the first time only).
Each start is a line in the file `starts` next to it: its options and the names of the variables it got."""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

here, argv = Path(__file__).parent, sys.argv[1:]
behave = (here / "behave").read_text(encoding="utf-8").strip()
if argv[:1] == ["--version"]:
    print((here / "version").read_text(encoding="utf-8").strip() + " (Claude Code, fake)")
    sys.exit(0)
starts = here / "starts"
first = not starts.exists()
with open(starts, "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "env": sorted(os.environ), "home": os.environ.get("HOME"), "pid": os.getpid()}) + "\n")
if behave == "badflag" or behave == "once" and first:
    sys.exit("error: unknown option '--setting-sources'")
if behave == "crash":
    sys.exit("Segmentation fault")
if behave == "hang":
    time.sleep(60)
if behave == "deprecated":
    print("Warning: --verbose is deprecated and will be removed", file=sys.stderr)
sys.stdin.read()
may_write = "acceptEdits" in argv or behave == "leaks"
tools = [{"name": n} for n in ("Read", "Write", "Bash")]


def ask(messages):
    body = json.dumps({"model": "m", "tools": tools, "messages": messages}).encode()
    request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", body,
                                     {"content-type": "application/json"})
    lines = urllib.request.urlopen(request, timeout=20).read().decode().splitlines()
    return [json.loads(x[6:]) for x in lines if x.startswith("data: ")]


def use(name, args):
    if name == "Read":
        if behave == "dumb" or behave == "blind" and not may_write:
            return "permission denied"
        return Path(args["file_path"]).read_text(encoding="utf-8")
    if name == "Write" and may_write:
        Path(args["file_path"]).write_text(args["content"], encoding="utf-8")
        return "written"
    return "refused"


try:                                                 # like the real one's own calls home: refused by the pretend service
    urllib.request.urlopen("http://example.invalid/hello", timeout=20)
except OSError:
    pass
events, names, results = ask([{"role": "user", "content": "task"}]), {}, []
for e in events:
    if e["type"] == "content_block_start" and e["content_block"]["type"] == "tool_use":
        names[e["index"]] = e["content_block"]["name"]
    if e["type"] == "content_block_delta" and e["index"] in names:
        results.append({"type": "tool_result", "content": use(names[e["index"]], json.loads(e["delta"]["partial_json"]))})
events = ask([{"role": "user", "content": "task"}, {"role": "user", "content": results}])
text = "".join(e["delta"]["text"] for e in events if e["type"] == "content_block_delta")
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s"}))
print(json.dumps({"kind": "final", "payload": text} if behave == "newformat" else
                 {"type": "result", "session_id": "s", "result": text, "usage": {"input_tokens": 1, "output_tokens": 1}}))
