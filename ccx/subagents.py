"""A sub-agent's own sub-agents (proposals F10–F14): limits on spend and quota, not on head count.

How many run at once, which model they use and how a piece is split stay the tool's own choice; ccx only sets the
edges. F10: concurrency is left to the tool unless quota is tight (then 2, or 1) or the lead gave a number. F11: the
spend cap is the piece's budget (`--budget`, a queue item's share) or `[subagents] max_usd`; a run over it stops as
over_budget and can be continued with more budget. F12: a Claude sub-run gets the Agent tool too, since its
sub-agents' spend shows up while it runs (stream events and <session>/subagents/*.jsonl, checked 2026-10-24 with
Claude Code 2.1.309). F13: their model is the tool's default, one rung down only when quota is tight (where
security.allowed_models limits the tool, the run's own model in place of that default). F14: a piece run
with `--parallel` says so in the words Codex's own instructions wait for ("explicitly asked ... sub-agents").
Since 2026-10-26 a brief that merely lists 3+ items no longer gets them: in round 5, 40/100 first runs got
the words, cost $0.007-0.024 more a run with no wall-clock gain, and 3/100 stopped as blocked in 7-8 s.

Measured caveat (PR #6, 2026-10-24): codex-cli 0.164 tells its model not to start sub-agents unless the user,
AGENTS.md or a skill explicitly asks; gpt-6-luna/low started none in 5 runs, even when asked. So these limits have
not been hit by a real run yet."""
from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path

DEFAULT_CAP_USD = 2.0
TIGHT = 1.0         # projected share of the tightest quota window at its reset: over the limit at this pace
SNUG = 0.8
PARALLEL = ("This task has parts that do not depend on each other. You are explicitly asked to use sub-agents for "
            "them: start one sub-agent per independent part (spawn_agent in Codex, the Agent tool in Claude Code), "
            "let them work in parallel, then combine their work and check the whole result yourself.")
# [subagents] fork_turns = "none" (B3 item 7, measured in M3; default "all" = today's wording): codex-cli 0.164.0's
# spawn_agent takes fork_turns ("Defaults to `all`; use `none` to start without parent history. Only `all` and `none`
# are supported", its tool definition in a real session of 2026-10-28). A child forked with all of the parent's
# history re-reads it on every one of its requests (~33.6k a child request measured, vs ~18-26k for a bare start).
# Claude's Agent tool never passes the parent's conversation, so the line is only for a Codex sub-agent.
FORK_NONE = (" When you call spawn_agent, pass fork_turns=\"none\" and put in its message everything that part needs "
             "(the files, the goal, the constraints and how to check it): it starts without this conversation.")
FORK_TURNS = ("all", "none")


def fork_turns(cfg: dict) -> str:
    """[subagents] fork_turns: "all" (default, the tool's own default) or "none"; anything else counts as "all"."""
    v = (cfg.get("subagents") or {}).get("fork_turns", "all")
    v = v.strip().lower() if isinstance(v, str) else "all"
    return v if v in FORK_TURNS else "all"


def parse_spec(value: str | None) -> str:
    """--subagents auto | off | N -> the same, validated."""
    v = (value or "auto").strip().lower()
    if v in ("auto", "off") or (v.isdigit() and int(v) > 0):
        return v
    raise ValueError("--subagents takes auto, off or a number")


def plan(agent: str, model: str, spec: str, quota: dict, ladder: dict, allow=None) -> dict:
    """What ccx sets for this attempt's own sub-agents: threads (None = the tool's default), model (None = the
    tool's default), and why. `allow` (agent, model) -> bool: security.allowed_models, given when it limits this agent.
    Their model is then never left to the tool: it is `model`, or with quota tight the next one down that it lists."""
    out = {"threads": None, "model": model if allow else None,
           "why": "a listed model; how many is left to the tool" if allow else "left to the tool"}
    if spec.isdigit():
        out.update(threads=int(spec), why=f"--subagents {spec}")
    share = quota.get(agent)
    if share is None:
        return out
    rungs = ladder.get(agent, [])
    from .tiermodels import _rung_of
    cur = _rung_of(agent, model, ladder)
    if share >= TIGHT:
        if not spec.isdigit():
            out["threads"] = 1
        below = rungs[rungs.index(cur) + 1:] if cur in rungs else []
        out["model"] = next((m for m in below if not allow or allow(agent, m)), out["model"])
        out["why"] = f"{agent} quota tight ({share:.0%} of a window projected at its reset)"
    elif share >= SNUG and not spec.isdigit():
        out.update(threads=2, why=f"{agent} quota snug ({share:.0%} projected)")
    return out


def cap_usd(budget: float | None, cfg: dict) -> float:
    """What an attempt's own sub-agents may spend: `budget`, else `[subagents] max_usd`. One that is no amount would hold
    nothing (nan, inf), so the usual one does."""
    from .config import warn_once
    raw = (cfg.get("subagents") or {}).get("max_usd", DEFAULT_CAP_USD) if budget is None else budget
    with suppress(TypeError, ValueError, OverflowError):
        if not isinstance(raw, bool) and 0 <= (usd := float(raw)) < float("inf"):
            return usd
    warn_once(f"[subagents] max_usd (or --budget) = {str(raw)[:40]} is no amount of USD: {DEFAULT_CAP_USD:g} holds")
    return DEFAULT_CAP_USD


def claude_children(session: str, cwd: Path, home: Path | None = None, since: float = 0.0,
                    unread: list | None = None) -> list[dict]:
    """Usage of a Claude session's own sub-agents so far, from <projects>/<cwd slug>/<session>/subagents/, a
    workflow's one level deeper (usage._helper_parent). `unread` gets the names of the files that cannot be opened.

    One entry per request (message id): a message logged on several lines keeps its last line, which has the final
    output count (#811). `since` (#819, `time.time()` seconds, default 0 = everything, as before) is the start of
    this attempt: a resumed session appends to the same files, so a row stamped before it belongs to an earlier
    attempt and is left out; a row stamped exactly `since` is kept, and a row with no usable `timestamp` is kept
    (it cannot be shown to be old), the same rules as `reqstats.attempt_lines` (#813)."""
    from .config import claude_home
    from .cliparts import usage_dict
    from .transcript import claude_project_dirs
    if since:
        from .usage import _ts
    d = next((x / session / "subagents" for x in claude_project_dirs(Path(cwd), home or claude_home())
              if (x / session / "subagents").exists()), Path(cwd) / session / "subagents")
    by_id: dict = {}
    for f in sorted([*d.glob("agent-*.jsonl"), *d.glob("workflows/*/agent-*.jsonl")]) if d.exists() else []:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            if unread is not None:
                unread.append(f.stem)
            continue
        for line in lines:
            if '"usage"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            m = e.get("message") or {}
            u = m.get("usage")
            if e.get("type") != "assistant" or not u:
                continue
            if since:
                stamp = e.get("timestamp")
                t = _ts(stamp) if isinstance(stamp, str) else None
                if t is not None and t < since:
                    continue
            # a row with no message id cannot be matched to another: each counts on its own
            cc = u.get("cache_creation") or {}
            key = m.get("id") if m.get("id") is not None else ("noid", len(by_id))
            by_id[key] = {"model": m.get("model") or "", "usage": usage_dict(
                fresh=u.get("input_tokens", 0) or 0, write=u.get("cache_creation_input_tokens", 0) or 0,
                write_1h=cc.get("ephemeral_1h_input_tokens", 0) or 0,        # costs more than a 5-minute one (#1650)
                cached=u.get("cache_read_input_tokens", 0) or 0, out=u.get("output_tokens", 0) or 0)}
    return list(by_id.values())