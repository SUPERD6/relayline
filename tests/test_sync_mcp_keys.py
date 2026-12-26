"""`ccx sync --only mcp` hands a server from one tool to the other without a key in its command, and not a connection
that is one tool's own."""
import json

import pytest

from ccx import sync
from ccx.backup import key_in_command
from ccx.config import Paths

KEY = "FAKE" + "x1" * 6
HEX = "0123456789abcdef" * 2


@pytest.mark.parametrize("args", [
    ["--api-key", KEY], ["--password", "1234"], ["--api-key=xy1"], ["-e", "TOKEN=abc"], ["https://u:pw1@h/x"],
    ["https://h/x?key=abcde1"], ["--header", "Authorization: Bearer abc"], ["--header", "x-api-key:abc12"], [HEX],
    ["--pat", "abcde"], ["--key", "abcdef"], ["-c", "X_SECRET='a b' prog"], ["ghp_" + "a1" * 15],
    ["--config", '{"apiKey":"abcdef1"}'], ["--connection-string", "Server=x;Password=ab1;"]])
def test_a_command_with_a_key(args):
    assert key_in_command("npx", args)


@pytest.mark.parametrize("args", [
    ["-y", "@modelcontextprotocol/server-github@2025.4.8"], ["docs.mjs", "mcp"], ["--token-file", "/home/x/t"],
    ["--api-key", "$KEY"], ["--api-key", "${API_KEY}"], ["-m", "mcp_server_time", "--local-timezone", "America/New_York"],
    ["--key", "~/.ssh/id"], ["C:\\Users\\me\\proj"], ["--port=8080", "--host", "127.0.0.1:80"], ["https://mcp.example.com/sse"],
    ["--max-tokens", "4096"], ["--env-file", ".env"], ["run", "-i", "--rm", "-e", "GITHUB_TOKEN", "ghcr.io/github/github-mcp-server"],
    ["--header", "Authorization: Bearer ${AUTH}"], ["postgresql://localhost/mydb"], []])
def test_a_command_without_one(args):
    assert not key_in_command("npx", args)


@pytest.fixture
def tools(tmp_path, monkeypatch):
    """(the hub, what was run, sync with a Codex config)"""
    home, ran = tmp_path / "codex", []
    home.mkdir()
    monkeypatch.setattr(sync, "codex_home", lambda: home)
    monkeypatch.setattr(sync, "find_bin", lambda name: name)
    monkeypatch.setattr(sync, "bin_argv", lambda name: [name])
    monkeypatch.setattr(sync, "_claude_has", lambda name: False)
    monkeypatch.setattr(sync, "_run_mcp", lambda argv, label: ran.append(argv))
    p = Paths(tmp_path / "hub")

    def run(servers: dict):
        (home / "config.toml").write_text("".join(
            f"[mcp_servers.{n}]\ncommand = {json.dumps(c)}\nargs = {json.dumps(a)}\n" for n, (c, a) in servers.items()), encoding="utf-8")
        plan = sync.sync_all(p, apply=True, parts=["mcp"])
        return plan, "\n".join([*plan.actions, *plan.warnings])
    return p, ran, run


def test_a_server_with_a_key_is_named_and_not_copied(tools):
    p, ran, run = tools
    plan, said = run({"docs": ("node", ["docs.mjs"]), "paid": ("npx", ["paid", "--api-key", KEY]), "inline": (f"paid --token {KEY}", [])})
    text = p.mcp_registry.read_text(encoding="utf-8")
    assert list(json.loads(text)["servers"]) == ["docs"] and [a[5] for a in ran] == ["docs"]
    assert KEY not in text + said + json.dumps(ran) and "'paid'" in said and "'inline'" in said


def test_one_an_earlier_version_copied_is_not_registered(tools):
    p, ran, run = tools
    p.mcp_registry.parent.mkdir(parents=True)
    p.mcp_registry.write_text(json.dumps({"servers": {
        "paid": {"command": "npx", "args": ["--api-key", KEY]},
        "ccx": {"command": "python", "args": ["/x/ccx/mcp_handoff.py", "serve", "--actor", "codex"]}}}), encoding="utf-8")
    plan, said = run({"paid": ("npx", ["--api-key", KEY])})
    assert ran == [] and KEY not in said and "'paid' not added to Claude" in said and "'ccx' not added to Codex" in said


def test_a_connection_to_ccx_stays_with_its_tool(tools):
    p, ran, run = tools
    serve = ["-I", "/x/ccx/mcp_handoff.py", "serve", "--state", "/s", "--room", "work", "--actor", "codex", "--jobs", "write"]
    plan, said = run({"ccx": ("python", serve)})
    assert ran == [] and not p.mcp_registry.exists() and "made for one tool" in said
    p.mcp_registry.parent.mkdir(parents=True, exist_ok=True)              # the person's own entry, for the tool it names
    p.mcp_registry.write_text(json.dumps({"servers": {"mine": {"command": "python", "args": serve, "targets": ["claude"]}}}), encoding="utf-8")
    run({})
    assert [a[5] for a in ran] == ["mine"]
