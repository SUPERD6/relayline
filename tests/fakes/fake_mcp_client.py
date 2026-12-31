"""The `mcp` commands of the three AI tools, as the real ones behaved on 2026-12-24 (Claude Code 2.1.358, Codex 0.180.0,
Antigravity 1.6.4). A copy named claude.py, codex.py or agy.py is that tool."""
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

ME, args = Path(__file__).stem, sys.argv[1:]
with open(Path(__file__).with_name("calls.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps([ME, *args]) + "\n")
assert args.pop(0) == "mcp", "no model may be asked"
verb, name = args.pop(0), None
bad = Path(__file__).with_name("fail")            # one line for each call that fails: "add" or "remove", of any tool or "codex add"
left = bad.read_text().splitlines() if bad.exists() else []
if left and left[0] in (verb.split("-")[0], f"{ME} {verb.split('-')[0]}"):
    bad.write_text("\n".join(left[1:]))
    sys.exit("cannot write the settings")
if left == ["lost"]:
    sys.exit(0)                                   # says it did, and did not


def pairs(flag):
    out = {}
    while flag in args and args.index(flag) < (args.index("--") if "--" in args else len(args)):
        i = args.index(flag)
        k, v = args[i + 1].split("=", 1)
        out[k] = v
        del args[i:i + 2]
    return out


if ME == "claude":
    assert args[:2] == ["-s", "local"]
    home = Path(os.environ["CLAUDE_CONFIG_DIR"])
    f = home / ".config.json" if (home / ".config.json").exists() else home / ".claude.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    have = data.setdefault("projects", {}).setdefault(top or os.getcwd(), {}).setdefault("mcpServers", {})
    name = args[2]
    if verb == "add-json":
        if name in have:
            sys.exit(f"MCP server {name} already exists in local config")
        have[name] = {"type": "stdio", **json.loads(args[3])}
    elif have.pop(name, None) is None:
        sys.exit(f"No MCP server found with name: {name}")
    f.write_text(json.dumps(data), encoding="utf-8")
elif ME == "codex":
    f = Path(os.environ["CODEX_HOME"]) / "config.toml"
    text = f.read_text(encoding="utf-8-sig") if f.exists() else ""
    env, name = pairs("--env"), args[0]
    head = f"\n[mcp_servers.{name}]\n"
    if head in text:                              # both verbs drop what is there, a time limit included
        a = text.index(head)
        b = text.find("\n[", a + len(head))
        while b >= 0 and text.startswith(f"\n[mcp_servers.{name}.", b):
            b = text.find("\n[", b + 2)
        before = text[:a]
        while Path(__file__).with_name("comments").exists() and before.rsplit("\n", 1)[-1].startswith("#"):
            before = before.rpartition("\n")[0]    # and the comments right above it
        text = before + (text[b:] if b >= 0 else "")
    if verb == "add":
        assert args[1] == "--"
        text += head + f"command = {json.dumps(args[2])}\nargs = {json.dumps(args[3:])}\n"
        if env:
            text += f"\n[mcp_servers.{name}.env]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in env.items())
        tomllib.loads(text)
    f.write_text(text, encoding="utf-8")
else:
    f = Path(os.environ["CCX_AGY_HOME"]) / "config" / "mcp_config.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"mcpServers": {}}
    env, name = pairs("-e"), args[0]
    if verb == "add":
        assert args[1] == "--"
        data["mcpServers"][name] = {"args": args[3:], "command": args[2], "disabled": False, "env": env}
    elif data["mcpServers"].pop(name, None) is None:
        sys.exit(f"no server {name}")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data), encoding="utf-8")
