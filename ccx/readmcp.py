"""#778: what a Claude read-mode run does about MCP tools.

`--tools` only picks built-in tools (claude 2.1.316 --help: "from the built-in set"), so it says nothing about MCP
tools. They load whenever MCP is on (`--mcp`, `[claude_subagent] mcp = true`, or a `--fork` run, which gets no
`--strict-mcp-config`). Under `--permission-mode dontAsk` an MCP tool nobody allowed is refused, but Claude Code merges
`permissions.allow` from every layer, so a rule in the user's own settings (`mcp__files__*`) lets that server's tools
run, write tools too. ccx cannot tell which MCP tools write (it never reads `~/.claude.json`, and a server's tool
list is only known at run time), so the default only says so: one stderr warning and a run.json field. The
`read_deny_mcp_tools` list lets the user name what to refuse; a deny outranks any allow at any layer.
Pure functions here; ccx/delegate.py wires them in."""
from __future__ import annotations


def mcp_loaded(perm: list[str]) -> bool:
    """Whether this Claude start loads user-level MCP servers: not with `--strict-mcp-config` unless `--mcp-config`
    gives servers (it then loads only those)."""
    if "--strict-mcp-config" not in perm:
        return True
    return any(a == "--mcp-config" or a.startswith("--mcp-config=") for a in perm)


def deny_rules(cfg: dict) -> list[str]:
    """The `[claude_subagent] read_deny_mcp_tools` entries, as deny rules: strings that start with `mcp__`
    (`mcp__files__*`, `mcp__files__write_file`, `mcp__*`). Anything else is not a rule for MCP tools and is
    ignored here (the caller warns about it)."""
    raw = (cfg.get("claude_subagent") or {}).get("read_deny_mcp_tools") or []
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    return [str(x).strip() for x in raw if str(x).strip().startswith("mcp__")]


def bad_entries(cfg: dict) -> list[str]:
    raw = (cfg.get("claude_subagent") or {}).get("read_deny_mcp_tools") or []
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    return [str(x).strip() for x in raw if str(x).strip() and not str(x).strip().startswith("mcp__")]


def state(perm: list[str], cfg: dict) -> tuple[str, str | None]:
    """(run.json `read_mcp_tools`, a warning or None). Call after the slim flags and the permissions are in `perm`."""
    rules = deny_rules(cfg)
    if not mcp_loaded(perm):
        return "no MCP servers loaded", None
    if rules:
        return "denied: " + " ".join(rules), None
    return ("open: MCP is on and ccx cannot tell which MCP tools write",
            "read mode with MCP on does not stop MCP tools that write files: ccx cannot tell which ones they are, and an "
            "allow rule for them in your own settings is honored. Name them in [claude_subagent] read_deny_mcp_tools "
            "(e.g. [\"mcp__files__*\"], or [\"mcp__*\"] for all) or run without --mcp (see docs/threat-model.md)")
