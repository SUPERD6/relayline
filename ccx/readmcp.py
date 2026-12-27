"""#778 (experimental): Claude read mode and MCP tools.

`--tools` picks only built-in tools, so MCP tools load whenever MCP is on, and a rule in the user's own settings
(`mcp__files__*`) can let a write tool run; ccx cannot tell which MCP tools write. The one switch is
`[claude_subagent] read_deny_mcp_tools`: its rules join `--disallowed-tools`. Without any rule ccx only says so
(once on stderr, and run.json `read_mcp_tools`); listing any rule counts as knowing.

Also what a run's MCP tools are on the way (`kept`, `launched`, `go_on`): a session that had them keeps them, ccx names
the person's Codex MCP servers an attempt went without, and goes on once with them when the sub-agent asks."""
from __future__ import annotations

import sys


def rules(cfg: dict) -> list[str]:
    raw = (cfg.get("claude_subagent") or {}).get("read_deny_mcp_tools") or []
    if isinstance(raw, str):
        raw = raw.split()
    return [str(x) for x in raw if str(x).strip()]


def deny(perm: list[str], cfg: dict) -> None:
    """Claude read mode: the user's own list of MCP deny rules joins --disallowed-tools; no list, no change to the start."""
    if rules(cfg):
        from .agents.claude_start import add_disallowed
        add_disallowed(perm, tuple(rules(cfg)))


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


def kept(req, prev: dict | None) -> bool | None:
    """req.mcp for a run that goes on: a session that had its MCP tools keeps them (a resume, and a new task on that
    session too: its history calls them), as True or as the name of the one that asked (`go_on`). The next leg of a
    job (--after, ccx/handover.py) has no history: its own --mcp holds."""
    if prev and req.mcp is None and prev.get("mcp_asked") and not (req.handover and not req.continued):
        return prev["mcp_asked"]
    return req.mcp


def own(mcp: bool | str | None) -> bool | None:
    """req.mcp as a Claude reads it: what a Codex asked for is not said about a Claude's own servers."""
    return None if isinstance(mcp, str) else mcp


def launched(record: dict, inv, cli: str, mode: str, cfg: dict, warned: bool) -> bool:
    """After an attempt's argv is made. ccx itself says which of the person's MCP servers it went without (the
    sub-agent may not): run.json `mcp_off`, gone when this attempt has none. Claude read mode (#778): `read_mcp_tools`,
    judged on the final argv (lean runs add --strict-mcp-config late), and its warning once a run. Returns warned."""
    if inv.mcp_off:
        record["mcp_off"] = inv.mcp_off
    else:
        record.pop("mcp_off", None)
    if cli == "claude" and mode == "read":
        record["read_mcp_tools"], warn = state(inv.argv, cfg)
        if warn and not warned:
            print(f"ccx: warning: {warn}", file=sys.stderr, flush=True)
            return True
    return warned


def go_on(record: dict, result, status, ended: bool, rung, last: bool = False) -> list[str]:
    """The servers this attempt went without that the sub-agent names in open_questions (mcp_off_note asks it to), when
    it is not done and did not end early (quota, capacity, login, model, timeout, a spend cap, a stop: each takes its
    own way). Then the run goes on once with them: `mcp_asked` (its name: as --mcp for a Codex from here on, so a
    resume keeps them and asks no more; not for a Claude, which was never given its own), the attempt's kind "mcp" (a
    missing tool, not the model's ability: learn, ways) and `mcp_retry`. `last`: no AI is called again in this run, but one that
    goes on in this session later has them. Once a run: from then on no attempt has an
    mcp_off to name (agents.codex.launch_kw)."""
    from .agents.codex import mcp_asked_for
    wanted = [] if status == "done" or ended else mcp_asked_for(record.get("mcp_off"), result)
    if wanted:
        record["mcp_asked"] = record["attempts"][-1].get("agent") or True
        if not last:                         # else it stays the try it was: how it ended says whether it is the same error again
            record["attempts"][-1]["kind"] = "mcp"
        record["mcp_retry"] = {"servers": wanted, "off": list(record["mcp_off"]), "from": rung,
                               "attempt": len(record["attempts"])}
        if last:
            not_gone_on(record)
    return [] if last else wanted


def not_gone_on(record: dict) -> None:
    """The one that asked for the servers was to go on with them and did not (a stop, a spending cap, the day's money:
    the run ended or went to an agent that has none of them): `mcp_retry` says so, agents.codex.launch_kw that it did."""
    if retry := record.get("mcp_retry"):
        retry.setdefault("started", False)
