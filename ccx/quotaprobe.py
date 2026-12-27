"""Asking for a fresh quota reading: one tiny request to a subscription whose last reading (ccx/quota.py) is missing or too
old, written down in <hub>/ccx/quota-refresh.json(l) so that a failed one is not repeated by every command."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import allowlist, childenv, learn, overflow, quota, runners, tiermodels
from .agents.claude import parse_claude
from .agents.codex import parse_codex
from .cliparts import CANNOT_READ, read_back
from .config import load_config, loads_deep_safe, models_in_use, no_hub
from .jsonfile import atomic_json


def probe(p) -> int:
    """Legacy --probe: keep the option, using the same tiny Claude probe as --refresh."""
    return (refresh(p, ["claude"]).get("claude") or {}).get("readings", 0)    # no Claude Code: nothing probed


def _refresh_file(p) -> Path:
    return p.state / "quota-refresh.json"


def _refresh_state(p) -> dict:
    try:
        return loads_deep_safe(_refresh_file(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _probe_agent(p, agent: str) -> dict:
    """No project context or delegation; Claude has no tools, Codex is read-only.
    Flags checked: Claude 2.1.316 / Codex 0.164.0 --help.
    Cost is the CLI's reported cost or an API-equivalent estimate, never invented when unavailable."""
    cfg = load_config(p)
    try:
        timeout = float((cfg.get("quota") or {}).get("probe_timeout", 15))
    except (TypeError, ValueError):
        timeout = 15
    if not 0 < timeout < float("inf"):
        timeout = 15

    row = {"ts": time.time(), "agent": agent, "source": "probe", "readings": 0,
           "cost_usd": None, "ae_usd": None, "target_usd": 0.005}
    if why := no_hub(p):
        row["skipped"] = f"not started: {why}"
        return row
    model = tiermodels.model(cfg, "T1", agent)
    olds = [o for o, new in models_in_use(p).get(agent, {}).items() if new == model]
    if olds:                               # `ccx models use` may have named one this account does not have
        tr = learn.module(p, "routing")
        has = tr.listed_models(agent) if hasattr(tr, "listed_models") else None
        if learn.is_unavailable(p, agent, model) or model not in (has or {model}):
            weakest = sorted(tr.load_priors()["rungs"], key=lambda r: r["theta"])
            model = next((r["model"] for r in weakest if r["agent"] == agent and r["model"] in olds), olds[0])
    v = allowlist.verdict(cfg, agent, model)
    if not v["allowed"]:       # #1059: a probe is a real request on the T1 model; no list entry for it, no probe
        row["skipped"] = (f"the quota probe would use {agent}:{model}, which is not in security.allowed_models "
                          f"({agent} allows: {', '.join(v['allowed_models'])}); not started, the reading stays as it was")
        return row
    try:
        from .agents import bin_argv
        argv = bin_argv(agent)
        if agent == "claude":
            argv += ["-p", "--model", model, "--effort", "low", "--output-format", "stream-json", "--verbose",
                     "--system-prompt", "Reply OK.", "--tools", "", "--strict-mcp-config",
                     "--disable-slash-commands", "--setting-sources", "", "--no-session-persistence",
                     "--max-budget-usd", "0.005"]
        else:
            argv += ["exec", "--json", "-m", model, "-s", "read-only", "--skip-git-repo-check",
                     "--ignore-user-config", "-c", 'model_reasoning_effort="low"',
                     "-c", 'web_search="disabled"', "-c", "features.multi_agent=false",
                     "-c", "features.plugins=false", "-c", "features.apps=false", "-"]
        env = childenv.subscription_env(os.environ, scrub=childenv.scrub_on(cfg), cfg=cfg)
        for name in childenv.INBOX:          # a probe never posts into the lead's conversation, switch or not
            env.pop(name, None)
        with tempfile.TemporaryDirectory(prefix="ccx-quota-") as tmp:
            proc = subprocess.Popen(argv, cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                    **runners.group_flags())
            try:
                stdout, stderr = proc.communicate("Reply OK. Do not use tools.", timeout=timeout)
            except BaseException:
                if not runners.kill_tree(proc.pid):
                    proc.kill()
                proc.communicate(timeout=2)
                raise
            r = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
        events = []
        for line in r.stdout.splitlines():
            try:
                ev = json.loads(line)
            except (ValueError, RecursionError):    # RecursionError: a line nested too deeply (#1148)
                continue
            if isinstance(ev, dict):        # `[]`, `3`, `null` are not events (#1109)
                events.append(ev)
        if agent == "claude":
            row["readings"] = quota.save_claude(p, events)
            oc = read_back(parse_claude, r.stdout, r.stderr, r.returncode)
        else:
            # The probe writes new session data: discard only that vendor's pre-probe readings.
            cache = quota._READINGS.get()
            if cache is not None:
                cache.pop((p.state, "codex"), None)
            row["readings"] = sum(r["ts"] >= row["ts"] for r in quota._readings(p, "codex"))
            oc = read_back(parse_codex, r.stdout, r.stderr, r.returncode)
        row.update(exit_code=r.returncode, usage=oc.usage, cost_usd=oc.cost_usd,
                   # no `requests=` on purpose: the probe is one tiny request (no history, no tools, a prompt of
                   # tens of thousands of tokens at most), far below Haiku's 100k-token long-prompt tier (#794)
                   ae_usd=learn.price_usd(p, agent, model, oc.usage) if oc.usage and not oc.usage_short else None)
        if not row["readings"]:
            row["error"] = "probe returned no quota windows; reading remains Unknown/stale"
        if r.returncode or (oc.error or "").startswith(CANNOT_READ):
            row["error"] = oc.error or oc.kind
    except (OSError, subprocess.SubprocessError) as e:
        row["error"] = f"{type(e).__name__}: {e}"
    return row


def _add(f: Path, row: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _note(write) -> None:
    """A full disk or a file that another program holds must not end the run that only asked for a newer reading."""
    try:
        write()
    except OSError as e:
        print(f"ccx: warning: when the quota was asked is not noted: {e}", file=sys.stderr, flush=True)


def refresh(p, agents: list[str] | None = None, *, max_age_min: float | None = None) -> dict:
    """Refresh each subscription once; Codex reuses current disk readings before spending a request.
    Attempts, including failures, are recorded so an unreadable quota cannot cause a probe on every command."""
    if max_age_min is None:
        max_age_min = float((load_config(p).get("quota") or {}).get("auto_refresh_min", 60) or 60)
    if max_age_min <= 0:
        max_age_min = 60                       # explicit refresh still works with automatic refresh off
    from .agents import find_bin
    state, out = _refresh_state(p), {}
    for agent in dict.fromkeys(agents if agents is not None else quota.refresh_order()):
        if agent not in quota.refresh_order():
            continue
        rs = quota._readings(p, "codex") if agent == "codex" else []
        windows = quota.pace(rs)
        current = bool(windows) and all(w.get("used") is not None and w["freshness"] <= max_age_min
                                        for w in windows.values())
        if not current and not find_bin(agent):
            # #1199: no CLI to probe with: no probe, no warning. A current reading on disk is still reported (Codex's
            # desktop app writes session files without a `codex` command on PATH); an old one gets a line saying why
            # it was not refreshed, while a tool with no reading at all is simply not there
            if rs:
                why = (f"no `{agent}` command on PATH: the {agent} quota reading on disk is older than "
                       f"{max_age_min:g} min and was not refreshed this time")
                print(f"ccx: {why}", file=sys.stderr, flush=True)
                out[agent] = {"agent": agent, "skipped": why, "readings": len(rs)}
            continue
        if not current:
            print(f"refreshing {agent} quota…", file=sys.stderr, flush=True)
        row = ({"ts": time.time(), "agent": agent, "source": "session_files", "readings": len(rs),
                "cost_usd": 0.0, "ae_usd": 0.0} if current else _probe_agent(p, agent))
        if row.get("error"):
            print(f"ccx: warning: {agent} quota refresh failed: {row['error']}", file=sys.stderr, flush=True)
        elif row.get("skipped"):         # #1059: not a failure: the person's model list leaves the probe out
            print(f"ccx: {row['skipped']}", file=sys.stderr, flush=True)
        state[agent] = row
        out[agent] = row
        _note(lambda row=row: _add(p.state / "quota-refresh.jsonl", row))
    _note(lambda: atomic_json(_refresh_file(p), state, cache=True))
    return out


def _costs_money(p, cfg: dict, agent: str, windows: dict) -> bool:
    """A window is used up until a reset still to come, and past it the tool goes on for money, or may: a request would
    cost some and could not say more."""
    return (any((w.get("used") or 0) >= 1 and (w.get("resets_at") or 0) > time.time() for w in windows.values())
            and overflow.held(overflow.state(cfg, agent, quota._readings(p, agent))))


def maybe_refresh(p, cfg: dict, agents: list[str] | None = None, given: dict | None = None) -> dict:
    """Refresh only an existing reading older than the interval; unknown subscriptions need --refresh.
    0/false disables automatic refresh; explicit --refresh still works."""
    minutes = (cfg.get("quota") or {}).get("auto_refresh_min", 60)
    if not minutes or float(minutes) <= 0 or os.environ.get("CCX_NO_QUOTA_PROBE") == "1":
        return {}
    from .agents import find_bin
    pr, state, due = quota.pressure(p), _refresh_state(p), []
    candidates = list(dict.fromkeys(agents if agents is not None else quota.refresh_order()))
    for ag in candidates:
        if ag not in quota.refresh_order() or ag in (given or {}) or not find_bin(ag):
            continue
        if ag == "claude" and not (cfg.get("quota") or {}).get("probe_claude", True):
            continue                         # retain the existing opt-out
        age = pr["freshness"].get(ag)
        stale = age is not None and age > float(minutes)
        if stale and _costs_money(p, cfg, ag, pr["pace"].get(ag) or {}):
            continue
        if stale and time.time() - (state.get(ag) or {}).get("ts", 0) >= float(minutes) * 60:
            due.append(ag)
    return refresh(p, due, max_age_min=float(minutes)) if due else {}
