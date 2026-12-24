"""#778 (experimental): Claude read mode and MCP tools.

`--tools` picks only built-in tools, so MCP tools load whenever MCP is on, and a rule in the user's own settings
(`mcp__files__*`) can let a write tool run; ccx cannot tell which MCP tools write. The one switch is
`[claude_subagent] read_deny_mcp_tools`: its rules join `--disallowed-tools`. Without any rule ccx only says so
(once on stderr, and run.json `read_mcp_tools`); listing any rule counts as knowing."""
from __future__ import annotations


def rules(cfg: dict) -> list[str]:
    raw = (cfg.get("claude_subagent") or {}).get("read_deny_mcp_tools") or []
    if isinstance(raw, str):
        raw = raw.split()
    return [str(x) for x in raw if str(x).strip()]


def state(argv: list[str], cfg: dict) -> tuple[str, str | None]:
    """(run.json `read_mcp_tools`, warning or None), judged on the final argv: `--strict-mcp-config` (added late for
    lean runs) means no MCP servers, unless `--mcp-config` supplies some; ccx's own search only reads."""
    from .readsearch import is_own
    if "--strict-mcp-config" in argv and not any(a.split("=")[0] == "--mcp-config" and not is_own(a) for a in argv):
        if not any(map(is_own, argv)):
            return "no MCP servers loaded", None
        return "only ccx's own search, which reads" + (
            "; your read_deny_mcp_tools may refuse it" if any(r.startswith(("mcp__*", "mcp__ccx_read")) for r in rules(cfg)) else ""), None
    if rules(cfg):
        return "denied: " + " ".join(rules(cfg)), None
    return ("open: MCP is on and ccx cannot tell which MCP tools write",
            "read mode with MCP on does not stop MCP tools that write files; ccx cannot tell which they are. List them in "
            "[claude_subagent] read_deny_mcp_tools (e.g. [\"mcp__files__*\"]) or run without --mcp (experimental, "
            "see docs/threat-model.md)")
