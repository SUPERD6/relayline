"""The baseline comparison's two arms (#629; preregistration docs/research/prereg/2026-11-28-baseline.zh.md, sections 0, 5, 8).

  self       the lead has no ccx at all: its Claude home is a fresh, empty CLAUDE_CONFIG_DIR.
  ccxroute   the same lead, with ccx installed the way `ccx sync` installs it for Claude (R7 `install_ccx_home`: CLAUDE.md
             holding only ccx's marked block, ccx's two hooks, ccx's bundled skills), and one switch on top:
             `lead.route_map = true` in its hub, written before the block is rendered (the same as `ccx sync --only
             memory --apply` after `ccx config set lead.route_map true`).

Only opt-in: nothing here runs unless `--arms self,ccxroute` is given to p4_long_session.py, and nothing changes any
ccx default. The two arms differ in what is installed and nothing else: same prompt (the common text plus the brief,
no sentence about how to work), same lead command line (apart from the settings file path), same tools, same cap.
The login is the person's CLAUDE_CODE_OAUTH_TOKEN, passed by name; no credential is read, copied or printed here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

SELF, ROUTE = "self", "ccxroute"
ARMS = (SELF, ROUTE)
LEAD_USD, CHILD_USD, EPISODE_SIZE = 1.5, 1.0, 1       # preregistration section 0 (written, not tunable)
TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"                 # a name only
ROUTE_SETTINGS = "[lead]\nroute_map = true\n"         # the one setting ccxroute changes
SETTINGS_PLACEHOLDER = "<lead-settings-file>"
SESSION_PLACEHOLDER = "<session-id>"
# a fresh home that ccx's install did not touch must hold nothing of these names
CCX_TRACE = re.compile(r"ccx|relayline|relayo", re.I)


def in_baseline(a) -> bool:
    """True for a run that asked for the baseline arms (the run-level switch main() sets)."""
    return bool(getattr(a, "baseline", False))


def requested(arms) -> bool:
    return ROUTE in tuple(arms)


def unit_kwargs(arm: str) -> dict:
    """PF.Unit fields of a baseline arm. Both are fresh, listable homes of a lead that may load skills; only ccxroute's
    gets ccx's install. self: config-dir (empty), ccxroute: ccx-home (the issue's wording)."""
    if arm == ROUTE:
        return {"claude": "ccx-home", "ccx_home": True, "skill_lead": True}
    return {"claude": "config-dir", "ccx_home": False, "skill_lead": True}


def configure_hub(hub: Path, arm: str) -> None:
    """ccxroute's hub gets lead.route_map = true; self's hub is left as it is. Before PF.prepare renders the home."""
    if arm == ROUTE:
        (Path(hub) / "ccx" / "settings.toml").write_text(ROUTE_SETTINGS, encoding="utf-8", newline="")


def validate(a, arms) -> None:
    """Refuse combinations that would not be the preregistered comparison. SystemExit before any model call."""
    if not requested(arms):
        if getattr(a, "neutral_prompt", False):
            raise SystemExit("--neutral-prompt applies to the baseline arms (--arms self,ccxroute); no model called")
        return
    problems = []
    if set(arms) != set(ARMS):
        problems.append("ccxroute runs only together with self: --arms self,ccxroute")
    if getattr(a, "claude_isolation", "flags") != "ccx-home":
        problems.append(f"--claude-isolation ccx-home is required (a fresh home per unit, logged in with {TOKEN_ENV} "
                        "by name)")
    if not getattr(a, "neutral_prompt", False):
        problems.append("--neutral-prompt is required (the two arms get one identical prompt)")
    if getattr(a, "focused_retry", False) or getattr(a, "focused_context", False):
        problems.append("--focused-retry / --focused-context are not part of the baseline")
    if getattr(a, "child_agent", None):
        problems.append("--child-agent is not part of the baseline")
    if getattr(a, "task_cap", None) is not None or getattr(a, "self_lead_budget", None) is not None:
        problems.append("--task-cap / --self-lead-budget are not part of the baseline (the lead cap is the same "
                        f"for both arms: --lead-budget {LEAD_USD:g})")
    if a.episode_size != EPISODE_SIZE:
        problems.append(f"--episode-size {EPISODE_SIZE} is required (one fresh lead session per task)")
    if float(a.lead_budget) != LEAD_USD or float(a.child_budget) != CHILD_USD:
        problems.append(f"--lead-budget {LEAD_USD:g} --child-budget {CHILD_USD:g} are required (preregistration section 0: "
                        f"each lead ${LEAD_USD:g} per task; ccxroute's sub-agents another ${CHILD_USD:g}, used only "
                        "if it delegates)")
    if getattr(a, "max_invalid_rows", None) != 3:
        problems.append("--max-invalid-rows 3 is required (preregistration section 5): past 3 invalid rows, which "
                        "include a row whose arm is not what it says, the run stops")
    if problems:
        raise SystemExit("baseline arms: " + "; ".join(problems) + "; no model called")


# ------------------------------------------------------------------ what the lead is started with

def lead_argv(argv: list[str]) -> list[str]:
    """The lead command line of both arms: the shipped p4 lead (r3.lead_argv, tools Read,Grep,Glob,Edit,Write,Bash, no
    Agent, --strict-mcp-config, a session file kept) without --disable-slash-commands and with the Skill tool, as a
    skill lead gets it (r5.skill_argv)."""
    import r5
    out = r5.skill_argv(list(argv))
    for flag in ("--disable-slash-commands", "--no-session-persistence"):
        if flag in out:
            raise ValueError(f"a baseline lead must not carry {flag}")
    for flag in ("--tools", "--allowed-tools"):
        if flag not in out or "Skill" not in out[out.index(flag) + 1].replace(",", " ").split():
            raise ValueError(f"a baseline lead needs Skill in {flag}")
    return out


def normalized_argv(argv: list[str], settings_file=None, sid=None) -> list[str]:
    """The argv with the only legitimately different parts (the unit's settings file path, the session id) replaced
    by placeholders, so two arms' lines can be compared and hashed."""
    out = list(argv)
    for flag, value in (("--settings", SETTINGS_PLACEHOLDER), ("--session-id", SESSION_PLACEHOLDER),
                        ("--resume", SESSION_PLACEHOLDER)):
        if flag in out and out.index(flag) + 1 < len(out):
            out[out.index(flag) + 1] = value
    return out


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def argv_sha256(argv: list[str]) -> str:
    return sha256_text(json.dumps(normalized_argv(argv), ensure_ascii=False))


# ------------------------------------------------------------------ the context a lead will load

def manifest(home: Path, hub: Path | None = None) -> dict:
    """What a fresh Claude home holds: every file's relative path, size and SHA-256 (see the hub path note below),
    whether any file names an MCP server, and the names of the skills. Reads only the folder it is given."""
    home = Path(home)
    hub_text = Path(hub).as_posix() if hub else None
    files, mcp = [], []
    for p in sorted(x for x in home.rglob("*") if x.is_file()) if home.is_dir() else []:
        data = p.read_bytes()
        entry = {"path": p.relative_to(home).as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        text = data.decode("utf-8", errors="replace")
        if hub_text and hub_text in text:
            # the hub's own path is in the file (CLAUDE.md @-imports its memory index): `sha256` is of the text with
            # it replaced by <hub>. CLAUDE.md and settings.json also name this checkout's ccx command (python and
            # ccx.py paths), so hashes compare on one machine and checkout only: freeze them from the evaluation clone.
            # The raw hash is kept apart
            entry.update(sha256_raw=entry["sha256"], sha256=sha256_text(text.replace(hub_text, "<hub>")),
                         hub_path_normalized=True)
        if "mcpServers" in text:
            mcp.append(entry["path"])
        files.append(entry)
    skills = sorted({f["path"].split("/")[1] for f in files if f["path"].startswith("skills/") and f["path"].count("/") >= 2})
    return {"files": files, "skills": skills, "mcp_entries": mcp, "n_files": len(files)}


def ccx_trace(home: Path) -> list[str]:
    """Relative paths in a fresh home that carry a ccx trace by name or content. The self arm's must be empty."""
    home = Path(home)
    out = []
    if not home.exists():
        return out
    for p in sorted(x for x in home.rglob("*")):
        rel = p.relative_to(home).as_posix()
        if CCX_TRACE.search(rel) or (p.is_file() and CCX_TRACE.search(p.read_text(encoding="utf-8", errors="replace"))):
            out.append(rel)
    return out


def render_home(arm: str, root: Path) -> tuple[Path, Path]:
    """Build one arm's home in `root` the way a unit's is built (no model, no login) and return (home, hub). Used
    by the dry run and the tests; PF.prepare builds the real one."""
    import preflight as PF
    root = Path(root)
    hub = root / f"hub-{arm}"
    (hub / "ccx").mkdir(parents=True)
    configure_hub(hub, arm)
    u = PF.Unit(f"0-0-{arm}", root, root / "repo", hub, **unit_kwargs(arm))
    if u.ccx_home:
        PF.install_ccx_home(u)
    else:
        Path(u.claude_dir).mkdir(parents=True, exist_ok=True)
    return Path(u.claude_dir), hub


def split_rule() -> dict:
    """The routing rule exactly as the lead is shown it, and the proven cells it names."""
    from ccx import lead_slim
    return {"route_map_guidance": lead_slim.route_map_guidance({"lead": {"route_map": True}}),
            "PROVEN_CELLS": [list(c) for c in lead_slim.PROVEN_CELLS]}


# ------------------------------------------------------------------ a dry run's report

def plan(a, arms, tasks, units, prompt_for, argv_for) -> dict:
    """What `--dry-run` prints for the baseline (preregistration section 8): both arms' home manifests, the routing
    rule text and PROVEN_CELLS, the complete lead argv, each prompt's SHA-256 and whether the two arms' are equal, the
    per-task caps and the reservation, the episode size. No model is called, nothing is read from a credential file.

    prompt_for(task, arm) and argv_for(arm) are the engine's own functions, so what is printed is what runs."""
    rule = split_rule()
    with tempfile.TemporaryDirectory(prefix="p4-baseline-") as tmp:
        homes, md = {}, ""
        for arm in ARMS:
            home, hub = render_home(arm, Path(tmp) / arm)
            homes[arm] = snapshot_home(home, hub)
            homes[arm]["claude_isolation"] = unit_kwargs(arm)["claude"]
            for f in homes[arm]["files"]:
                f.pop("sha256_raw", None)         # holds this dry run's temporary folder name: not printed
            if arm == ROUTE:
                md = (home / "CLAUDE.md").read_text(encoding="utf-8")
    argv = {arm: argv_for(arm) for arm in ARMS}
    shown = {arm: normalized_argv(argv[arm]) for arm in ARMS}
    prompts = {arm: {t["id"]: sha256_text(prompt_for(t, arm)) for t in tasks} for arm in ARMS}
    caps = {arm: {"lead_usd": LEAD_USD, "child_usd": 0.0 if arm == SELF else CHILD_USD,
                  "reservation_usd": LEAD_USD + (0.0 if arm == SELF else CHILD_USD)} for arm in ARMS}
    return {
        "arms": list(ARMS),
        "home": homes,
        "route_map_rule": rule["route_map_guidance"],
        "route_map_rule_in_ccxroute_claude_md": rule["route_map_guidance"] in md,
        "PROVEN_CELLS": rule["PROVEN_CELLS"],
        "lead_argv": shown,
        "lead_argv_identical": shown[SELF] == shown[ROUTE],
        "lead_argv_sha256": {arm: argv_sha256(argv[arm]) for arm in ARMS},
        "settings_file_note": f"{SETTINGS_PLACEHOLDER} is each unit's own file; the two differ only in that path "
                              "(and the session id)",
        "prompt_sha256": prompts,
        "prompt_identical": prompts[SELF] == prompts[ROUTE],
        "caps": caps,
        "episode_size": a.episode_size,
        "max_invalid_rows": getattr(a, "max_invalid_rows", None),
        "login": {"env": TOKEN_ENV, "set": TOKEN_ENV in os.environ,
                  "note": "passed to the lead by name through the unit's environment allow-list; never read or printed"},
        "mcp": "none expected: install_ccx_home writes no MCP entry (mcp_entries lists any file that names one); "
               "--strict-mcp-config stays on both arms",
        "runtime_checks": [
            "each row's init event: ccxroute lists every ccx skill, self lists none (baseline.ccx_skills_listed / "
            "baseline.ccx_skills_in_self)",
            "each row: baseline.home_files is the unit's real home listing; self's must be empty and carry no ccx trace",
            "each row: baseline.lead_argv_sha256 equal across the arms",
        ],
    }


# ------------------------------------------------------------------ per-row facts

def request_usage(stream: str) -> list[dict]:
    """Per request of the lead (an assistant message that is not a sub-agent's), in order: new input, cache read, cache
    write and output tokens. The same de-duplication by message id as p4's telemetry()."""
    import preflight as PF
    seen: dict = {}
    for ev in PF._events(stream):
        if ev.get("type") == "assistant" and not ev.get("parent_tool_use_id"):
            msg = ev.get("message") or {}
            if msg.get("usage"):
                seen[msg.get("id") or len(seen)] = msg["usage"]
    return [{"input_tokens": int(u.get("input_tokens") or 0),
             "cache_read_tokens": int(u.get("cache_read_input_tokens") or 0),
             "cache_write_tokens": int(u.get("cache_creation_input_tokens") or 0),
             "output_tokens": int(u.get("output_tokens") or 0)} for u in seen.values()]


# `ccx <sub>`, `ccx.py <sub>`, `python -m ccx <sub>` and the P4 receipt, in a Bash command's text
_CCX_CALL = re.compile(r"(?:\bccx(?:\.py)?|-m\s+ccx|p4_receipt\.py)[\"']?\s+([a-z][a-z-]*)")


def ccx_calls(stream: str) -> dict:
    """How often the lead's Bash tool ran a ccx command, by sub-command word only (no argument text is kept)."""
    import preflight as PF
    by: dict = {}
    for ev in PF._events(stream):
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        if ev.get("type") != "assistant" or ev.get("parent_tool_use_id"):
            continue
        for c in msg.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Bash":
                for m in _CCX_CALL.finditer(str((c.get("input") or {}).get("command") or "")):
                    by[m.group(1)] = by.get(m.group(1), 0) + 1
    return {"total": sum(by.values()), "by_subcommand": dict(sorted(by.items()))}


def init_skills(stream: str) -> list[str] | None:
    """Skill names (no plugin prefix) of the lead's init event; None when the stream has no init event."""
    import preflight as PF
    for ev in PF._events(stream):
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            return sorted({PF._skill_name(x) for x in ev.get("skills") or []})
    return None


def snapshot_home(home: Path, hub: Path | None = None) -> dict:
    """A fresh home's listing and ccx traces, taken before the lead starts (afterwards Claude Code writes its own
    session files into it)."""
    return {**manifest(home, hub), "ccx_trace": ccx_trace(home)}


def row_facts(arm: str, stream: str, home: dict, argv: list[str], row: dict, child_cap: float) -> dict:
    """The `baseline` block of a result row: per-request tokens, ccx calls, dispatches, the home as it was when the
    lead started (`home`, from snapshot_home), the skills the lead saw, the argv hash, and the checks that make a row
    invalid (`invalid`: a reason or None)."""
    import preflight as PF
    import r5
    listed = init_skills(stream)
    ccx_names = set(PF.ccx_skill_names())
    seen = set(listed or ())
    facts = {"arm": arm, "request_tokens": request_usage(stream), "ccx_calls": ccx_calls(stream),
             "dispatches": len(row.get("ccx_run_ids") or []),
             "home_files": home["files"], "home_skills": home["skills"], "home_mcp_entries": home["mcp_entries"],
             "ccx_trace_in_home": home["ccx_trace"], "init_skills": listed,
             "skill_calls": r5.TL.lead_stream(stream)["skills"],
             "lead_argv_sha256": argv_sha256(argv),
             "child_allowance_usd": child_cap,
             "child_over_allowance": (row.get("ccx_usd") or 0) > child_cap + 1e-9}
    if arm == ROUTE:
        facts["ccx_skills_listed"] = None if listed is None else ccx_names <= seen
    else:
        facts["ccx_skills_in_self"] = None if listed is None else sorted(ccx_names & seen)
    facts["invalid"] = invalid_reason(arm, facts)
    return facts


def invalid_reason(arm: str, facts: dict) -> str | None:
    """A row that is not what its arm says: self with any ccx in its home or init, ccxroute without ccx's skills in
    its init, a home with an MCP entry."""
    if facts.get("home_mcp_entries"):
        return "baseline_home_has_mcp_entry"
    if arm == SELF:
        if facts.get("ccx_trace_in_home") or facts.get("home_files"):
            return "self_home_not_empty"
        if facts.get("ccx_skills_in_self"):
            return "self_has_ccx_skills"
    elif facts.get("ccx_skills_listed") is not True:
        return "ccxroute_skills_not_listed"
    return None
