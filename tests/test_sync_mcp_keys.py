"""`ccx sync --only mcp` hands a server from one tool to the other without a key in its command, and not a connection
that is one tool's own."""
import json

import pytest

from ccx import sync
from ccx.backup import key_in_command
from ccx.config import Paths

KEY = "FAKE" + "x1" * 6
HEX = "0123456789abcdef" * 2
UUID = "0a1b2c3d-1111-2222-3333-0a1b2c3d4e5f"


@pytest.mark.parametrize("args", [
    ["--api-key", KEY], ["--password", "1234"], ["--api-key=xy1"], ["-e", "TOKEN=abc"], ["https://u:pw1@h/x"],
    ["https://h/x?key=abcde1"], ["--header", "Authorization: Bearer abc"], ["--header", "x-api-key:abc12"], [HEX],
    ["--pat", "abcde"], ["--key", "abcdef"], ["-c", "X_SECRET='a b' prog"], ["ghp_" + "a1" * 15],
    ["--config", '{"apiKey":"abcdef1"}'], ["--config", '"{\\"exaApiKey\\":\\"' + UUID + '\\"}"'], ["--config", '{"key":"abc1"}'],
    [f"https://mcp.example.com/fc-{HEX}/v2/mcp"], [f"https://mcp.example.com/api/{UUID}/mcp"], [f"sbp_{HEX}"], ["--auth", "me:hunter2"],
    ["me:hunter2@tcp(localhost:3306)/db"], ["-e", "PGPASSWORD=1234"],
    ["https://mcp.example.com/s/" + "aB3" * 9 + "/mcp"], ["postgresql://postgres:123456@localhost/db"], ["https://me:1234@h/x"],
    ["--auth=me:hunter2"], ["--user=me:hunter2"], ["-ume:hunter2"], ["-u", "me:1234"], ["--from", "git+https://abcd1234efgh5678@dev.example.com/o/r"],
    ["-e", "API_KEYS=abc123,def456"], ["--api-keys", "abc123"], ["--cookies", "session=abc"], ["aB3" * 9],
    ["https://eth.example.com/v2/aB3xY9kL-mN2pQrS7tUvW_xyz12"], ["wss://eth.example.com/v2/aB3xY9kL-mN2pQrS7tUvW_xyz12"], ["--connection-string", "Server=x;Password=ab1;"],
    ["--api-key", "AZ12_XY34_9876"], ["--api-key=AZ12_XY34_9876"], ["-e", "TOKEN=AZ12_XY34_9876"], ["--token", "ABCD_EFGH_IJKL"], ["--api-key", "KEY_AZ12_9876"],
    ["--header", "Authorization: Bearer AZ12_XY34_9876"], ["https://h/x?key=AZ12_XY34_9876"], ["--auth", "me:AZ12_XY34_9876"]])
def test_a_command_with_a_key(args):
    assert key_in_command("npx", args)


@pytest.mark.parametrize("args", [
    ["-y", "@modelcontextprotocol/server-github@2025.4.8"], ["docs.mjs", "mcp"], ["--token-file", "/home/x/t"],
    ["--api-key", "$KEY"], ["--api-key", "${API_KEY}"], ["-m", "mcp_server_time", "--local-timezone", "America/New_York"],
    ["--key", "~/.ssh/id"], ["C:\\Users\\me\\proj"], ["--port=8080", "--host", "127.0.0.1:80"], ["https://mcp.example.com/sse"],
    ["--max-tokens", "4096"], ["--env-file", ".env"], ["run", "-i", "--rm", "-e", "GITHUB_TOKEN", "ghcr.io/github/github-mcp-server"],
    ["--header", "Authorization: Bearer ${AUTH}"], ["postgresql://localhost/mydb"], [],
    ["run", "--user", "1000:1000", "img"], ["-u", "1000:1000"], ["--user-data-dir=C:\\Users\\me\\p"], ["--max-tokens=4096"],
    ["-e", "MAX_TOKENS=4096"], ["--proxy-bypass", "localhost"], ["--from", f"git+https://github.com/o/r@{HEX}01234567", "r"],
    ["run", f"ghcr.io/o/img@sha256:{HEX}{HEX}"], ["run", f"ghcr.io/o/img:1.2@sha256:{HEX}{HEX}"], ["--no-token", "--port", "8080"],
    ["postgresql://me:$PGPASSWORD@localhost/db"], ["git@github.com:o/r.git"], ["https://github.com/o/r#" + HEX + "01234567"],
    ["C:\\Users\\Me\\MyServer2024Build\\run.js"], ["-v", "/srv/data:/data"], ["--key-env", "MY_KEY"], ["--api-key=${API_KEY}", "stdio"],
    ["--token-file=/home/x/t", "serve"], ["-v", "/home/me/.aws/credentials:/root/.aws/credentials:ro"], ["--user", "node:node"],
    ["--config", '{"apiKey":""}'], ["-e", "TOKEN=", "img"], [f"https://raw.githubusercontent.com/o/r/{HEX}01234567/s.py"],
    ["ssh://git@github.com/o/r"], ["postgresql://postgres@localhost/db"],
    ["--api-key", "MY_API_KEY"], ["-e", "TOKEN=GITHUB_TOKEN_2"], ["--bearer-token-env-var", "MY_SERVICE"], ["--access-key", "AWS_ACCESS_KEY_ID"], ["--rooms", "a", "--actor-id", "5"], ["--key-env", "AZ12_XY34_9876"]])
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

    def run(servers: dict, apply=True):
        (home / "config.toml").write_text("".join(
            f"[mcp_servers.{n}]\ncommand = {json.dumps(c)}\nargs = {json.dumps(a)}\n" for n, (c, a) in servers.items()), encoding="utf-8")
        plan = sync.sync_all(p, apply=apply, parts=["mcp"])
        return plan, "\n".join([*plan.actions, *plan.warnings])
    return p, ran, run


def test_a_server_with_a_key_is_named_and_not_copied(tools):
    p, ran, run = tools
    plan, said = run({"docs": ("node", ["docs.mjs"]), "paid": ("npx", ["paid", "--api-key", KEY]), "inline": (f"paid --token {KEY}", [])})
    text = p.mcp_registry.read_text(encoding="utf-8")
    assert list(json.loads(text)["servers"]) == ["docs"] and [a[5] for a in ran] == ["docs"]
    assert KEY not in text + said + json.dumps(ran) and "'paid'" in said and "'inline'" in said


@pytest.mark.parametrize("there, apply", [(False, True), (True, True), (True, False)])
def test_one_an_earlier_version_copied_is_said_and_not_registered(tools, monkeypatch, there, apply):
    p, ran, run = tools
    monkeypatch.setattr(sync, "_claude_has", lambda name: there)
    p.mcp_registry.parent.mkdir(parents=True)
    p.mcp_registry.write_text(json.dumps({"servers": {
        "paid": {"command": "npx", "args": ["--api-key", KEY]},
        "ccx": {"command": "python", "args": ["/x/ccx/mcp_handoff.py", "serve", "--actor", "codex"]}}}), encoding="utf-8")
    plan, said = run({"paid": ("npx", ["--api-key", KEY])}, apply)
    assert ran == [] and KEY not in said and "'paid' in " in said and "'ccx' in " in said and "take it out" in said


def test_what_ccx_cannot_add_does_not_stop_the_rest(tools, monkeypatch):
    p, ran, run = tools
    p.mcp_registry.parent.mkdir(parents=True)
    p.mcp_registry.write_text(json.dumps({"mcpServers": {
        "web": {"type": "http", "url": "https://h/mcp"}, "odd": {"command": "x", "args": 5}, "none": {"command": "x", "args": None}, "docs": {"command": "node"}}}), encoding="utf-8")
    plan, said = run({})
    assert {a[5] if a[0] == "claude" else a[3] for a in ran} == {"docs"} and "'web' not added to Codex" in said and "'web' not added to Claude" in said
    assert "'odd' in " in said and "'none' in " in said and "not a list" in said
    monkeypatch.setattr(sync, "_claude_has", lambda name: True)
    ran.clear()
    plan, said = run({"web": ("x", []), "docs": ("node", [])})
    assert ran == [] and "'web'" not in said


def test_a_connection_to_ccx_stays_with_its_tool(tools):
    p, ran, run = tools
    serve = ["-I", "/x/ccx/mcp_handoff.py", "serve", "--state", "/s", "--room", "work", "--actor", "codex", "--jobs", "write"]
    plan, said = run({"ccx": ("python", serve)})
    assert ran == [] and not p.mcp_registry.exists() and "made for one tool" in said
    p.mcp_registry.parent.mkdir(parents=True, exist_ok=True)              # the person's own entry, for the tool it names
    p.mcp_registry.write_text(json.dumps({"servers": {"mine": {"command": "python", "args": serve, "targets": ["claude"]}}}), encoding="utf-8")
    run({})
    assert [a[5] for a in ran] == ["mine"]
    for targets, may in (("claude,codex", False), ("claude", True), ([], True)):
        p.mcp_registry.write_text(json.dumps({"servers": {"mine": {"command": "python", "args": serve, "targets": targets}}}), encoding="utf-8")
        assert ("made for one tool" not in run({})[1]) is may


@pytest.mark.parametrize("command, args", [
    ("python", ["C:\\x\\CCX\\MCP_HANDOFF.py", "serve", "--state", "s", "--room", "work", "--actor", "codex", "--rules-ok"]),
    ("my-start.cmd", ["serve", "--room", "work", "--actor", "codex"]), ("my-start.cmd", ["practice", "--folder", "d", "--actor=home"]), ("cmd", ["/c", "python -m ccx.Mcp_Handoff serve --actor codex"])])
def test_a_connection_to_ccx_is_known_however_it_is_written(tools, command, args):
    p, ran, run = tools
    assert "made for one tool" in run({"ccx": (command, args)})[1] and ran == [] and not p.mcp_registry.exists()
