"""A two-client MCP handoff on synthetic data. No installed tools, account, network or desktop needed."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
ENDPOINT = [sys.executable, "-I", "-S", "-B", str(SOURCE / "ccx" / "mcp_handoff.py")]
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {}}


def run(args, messages):
    result = subprocess.run(ENDPOINT + args, input=b"".join(
        json.dumps(m).encode() + b"\n" for m in messages), capture_output=True, timeout=20, check=True)
    return [json.loads(line) for line in result.stdout.splitlines()]


def client(base, actor, calls):
    """One host process per visit. Alpha uses initialize, beta uses per-request metadata."""
    if actor == "alpha":
        meta = {}
        batch = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "alpha", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}]
    else:
        meta = {"_meta": META}
        batch = [{"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": meta}]
    for n, (name, args) in enumerate(calls, 2):
        batch.append({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                      "params": {**meta, "name": "ccx_" + name, "arguments": args}})
    replies = run(["serve", *base, "--actor", actor, "--write"], batch)
    if [r.get("id") for r in replies] != list(range(1, len(calls) + 2)) or "result" not in replies[0]:
        raise RuntimeError("unexpected response sequence")
    output = []
    for response in replies[1:]:
        if "error" in response or response["result"].get("isError"):
            raise RuntimeError("handoff tool failed")
        output.append(response["result"]["structuredContent"])
    return output


def demo(root):
    project = root / "sample"
    project.mkdir()
    base = ["--state", str(root / "state"), "--room", "sample"]
    run(["init", *base, "--project", str(project), "--members", "alpha", "beta"], [])
    ask = ("request", {"to": "beta", "request_id": "example-1", "message": "Which check failed?"})
    sent, = client(base, "alpha", [ask])
    if sent["message"] != ask[1]["message"]:
        raise RuntimeError("unexpected question in the initial receipt")
    ticket = sent["ticket"]
    print(f"alpha  -> {ticket[:8]}  {sent['message']}  [sender closed]")
    inbox, = client(base, "beta", [("inbox", {})])
    if inbox["items"] != [sent]:
        raise RuntimeError("missing receipt after disconnect")
    key = {"ticket": ticket, "claim_id": "worker-1"}
    answer = "Check B failed."
    claim, reply = client(base, "beta", [("claim", key), ("reply", {**key, "message": answer})])
    if (claim["state"] != "claimed" or reply["state"] != "replied" or claim["ticket"] != ticket
            or reply["ticket"] != ticket or reply["reply"] != answer):
        raise RuntimeError("unexpected claim or reply")
    print(f"beta   -> {claim['ticket'][:8]}  claimed and replied  [recipient closed]")
    replay, inbox = client(base, "alpha", [ask, ("inbox", {})])
    if replay != reply or inbox["items"] != [reply] or reply["accepted"] or not reply["untrusted"]:
        raise RuntimeError("inconsistent or duplicate result")
    print(f"alpha  <- {replay['ticket'][:8]}  {replay['reply']}  [reconnected, 1 receipt, not accepted]")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="ccx-example-") as tmp:
        demo(Path(tmp))
    print("PASS  Local MCP round trip with scripted peers. No models or dispatch.")
