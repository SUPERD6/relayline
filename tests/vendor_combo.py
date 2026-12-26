"""#1199: which agent CLIs a machine has, set per test, and the outputs that depend on it.

`installed(monkeypatch, names)` makes exactly `names` look installed (each on its fake CLI) and every other agent
look absent, even on a machine that has the real CLIs on PATH. `snapshot()` collects, in one process, what routing,
quota refresh, the memory blocks `ccx sync` writes and the page's switch-lead buttons say. With Claude Code and
Codex both installed it must equal tests/data/vendor_baseline_both.json, recorded from the code before #1199 (the
first commit of that PR, again from main after #1204): people who have both see no change, down to the rung and the
way task-routing recommends. task-routing is pinned to a frozen priors file and a fixed day (pinned()), so a price
update or a later day cannot move what is compared. Record again only for a change meant to alter it:
CCX_WRITE_VENDOR_BASELINE=1 python -m pytest -q tests/test_vendor_combos.py -k baseline"""
from __future__ import annotations

import copy
import json
import os
import sys
import time
import tomllib
import types
from pathlib import Path
from unittest import mock

FAKES = Path(__file__).resolve().parent / "fakes"
BASELINE = Path(__file__).resolve().parent / "data" / "vendor_baseline_both.json"
PRIORS = Path(__file__).resolve().parent / "data" / "vendor_priors.toml"
with open(PRIORS, "rb") as _fh:
    FROZEN_PRIORS = tomllib.load(_fh)
# ten days after the frozen priors' date: task-routing's "priors are N days old" note stays off
NOW = time.mktime(time.strptime(FROZEN_PRIORS["as_of"], "%Y-%m-%d")) + 10 * 86400
LEAD_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CCX_LEAD", "DSH_SESSION_ID")


def added_since(want: dict) -> set[str]:
    """Adapters registered after a baseline was recorded: in agents.NAMES but in none of its lists of tools. Adding a
    tool (an adapter file and its name in config.DELEGATE_AGENTS) must not need a baseline recorded again (#1253)."""
    from ccx import agents
    seen = set(want.get("names") or ()) | {row.get("agent") for row in (want.get("agents") or {}).get("agents", [])}
    return set(agents.NAMES) - seen


def only_recorded(got, new: set[str]):
    """`got` without what is about the tools in `new` (not installed in these snapshots): their place in the lists of
    every adapter, their rows (`agents`, `quota_view`, `readiness`) and the setup line that says one is not installed.
    Everything about the recorded tools is compared as it is."""
    if not new:
        return got
    if isinstance(got, dict):
        return {k: only_recorded(v, new) for k, v in got.items() if k not in new}
    if isinstance(got, list):
        return [only_recorded(v, new) for v in got
                if not ((isinstance(v, str) and v in new) or (isinstance(v, dict) and v.get("agent") in new))]
    if isinstance(got, str) and "\n" in got:
        return "\n".join(x for x in got.split("\n") if not (x.split()[:1] and x.split()[0] in new
                                                            and "not installed" in x))
    return got


def installed(monkeypatch, names) -> None:
    """Only `names` are installed: find_bin answers from this list in every module that imported it by name."""
    names = tuple(names)
    import ccx.cli  # noqa: F401 — load the modules first, so each `from .agents import find_bin` is there to patch
    import ccx.commands
    import ccx.setup  # noqa: F401
    ccx.commands.modules()          # a command's module loads when it is used (#1686): these too

    def find_bin(agent: str):
        return str(FAKES / f"fake_{agent}.py") if agent in names else None
    for mod in [m for k, m in list(sys.modules.items()) if k == "ccx" or k.startswith("ccx.")]:
        if getattr(mod, "find_bin", None) is not None:
            monkeypatch.setattr(mod, "find_bin", find_bin, raising=False)
        if getattr(mod, "path_bin", None) is not None:      # "on PATH" (sync.on_path) too: a real CLI is not seen
            monkeypatch.setattr(mod, "path_bin", find_bin, raising=False)
    from ccx.agents import NAMES
    for agent in NAMES:
        monkeypatch.delenv(f"CCX_{agent.upper()}_BIN", raising=False)
    # no lead tool around (run as CI does), no A/B sample, no probe of a real quota
    for var in LEAD_VARS:
        monkeypatch.delenv(var, raising=False)
    for var in [k for k in os.environ if k.startswith("CODEX_") and k not in ("CODEX_HOME", "CODEX_SQLITE_HOME")]:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CCX_AB_RATE", "0")
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    monkeypatch.setenv("CCX_NO_BENCH_REFRESH", "1")


def pinned(monkeypatch, priors: dict | None = None) -> None:
    """Every task-routing module ccx loads from here on reads `priors` (default: the frozen copy) and sees the clock
    at NOW. Only that module's clock: the rest of ccx (locks, records) keeps the real one."""
    from ccx import learn
    pri = FROZEN_PRIORS if priors is None else priors
    real = learn._load
    clock = types.SimpleNamespace(**{n: getattr(time, n) for n in dir(time) if not n.startswith("_")})
    clock.time = lambda: NOW

    def load(path: str, hub: str):
        mod = real(path, hub)
        if Path(path).name == "task_routing.py":
            mod.load_priors = lambda path=None: copy.deepcopy(pri)
            mod.time = clock
        return mod
    monkeypatch.setattr(learn, "_load", load)


def cheaper(priors: dict, agent: str, factor: float = 100) -> dict:
    """A copy of `priors` in which every price `agent`'s rungs use is `factor` times lower."""
    out = copy.deepcopy(priors)
    for name in {r["price"] for r in out["rungs"] if r["agent"] == agent}:
        for k, v in out["prices"][name].items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out["prices"][name][k] = v / factor
    return out


def _plain(value, swaps: dict[str, str]):
    """JSON-safe, with this test's temporary paths replaced by names."""
    text = json.dumps(value, ensure_ascii=False, sort_keys=False, default=str)
    for path, name in swaps.items():
        for form in (path, path.replace("\\", "/"), json.dumps(path)[1:-1]):
            text = text.replace(form, name)
    return json.loads(text)


def snapshot(tmp_path: Path, monkeypatch, callers=("claude", "codex", "user"),
             switches=(("codex", "claude"), ("claude", "codex")), priors: dict | None = None) -> dict:
    """What a person sees, for the agents installed() made present. Nothing here starts a CLI. `callers`: the
    leads routing is asked for; `switches`: (from, to) handoffs, each in its own project, whose switch-lead
    buttons are read."""
    from ccx import agents, config, quota, quotaprobe, sync, ui
    from ccx import project as proj
    from ccx.cli import parse
    from ccx.commands.common import resolve
    from ccx.commands.delegation import _route
    from ccx.config import load_config, paths
    pinned(monkeypatch, priors)
    p = paths()
    cfg = load_config(p)
    out: dict = {"names": list(agents.NAMES), "config_agents": list(config.AGENTS), "leads": list(agents.leads())}

    route = {}
    for caller in callers:
        for label, spec in (("keywords", {"brief": "implement parser"}), ("difficulty", {"brief": "implement parser",
                                                                                         "b": 4})):
            kw, info = resolve({**spec, "to": "auto"}, caller, p, cfg)
            route[f"{caller}:{label}"] = {"kwargs": kw and {k: v for k, v in kw.items() if k != "route"},
                                          "route": info}
    out["resolve"] = route
    out["ccx_route"] = {" ".join(args): _route(parse(["route", *args]))
                        for args in (["implement parser"], ["--b", "4"],
                                     ["--b", "4", "--lead", "claude:opus:max", "--lead-ctx", "1000"])}

    probed: list[str] = []

    def fake_probe(_p, agent):
        probed.append(agent)
        return {"agent": agent, "probe": "fake"}
    with mock.patch.object(quotaprobe, "_probe_agent", fake_probe):
        refreshed = quotaprobe.refresh(p)
    out["quota_refresh"] = {"probed": probed, "result": refreshed}
    out["quota_summary"] = quota.summary(p)
    rd = ui.Reader(p)
    out["quota_view"] = [{k: row.get(k) for k in ("agent", "reader", "refresh_command", "unknown")}
                         for row in ui.quota_view(rd)]

    switch = {}
    for by, to in switches:
        root = tmp_path / f"proj-{to}"
        root.mkdir()
        proj.handoff(root, by, to, "done: x")
        sw = ui.lead_switch(rd, root, [])
        switch[to] = {"current": sw["current"], "buttons": [(b["label"], b["handoff"]) for b in sw["ctl"]]}
    out["lead_switch"] = switch

    monkeypatch.setattr(sync, "ccx_command", lambda: "ccx ")
    p.memory.mkdir(parents=True, exist_ok=True)
    p.memory_index.write_text("# snapshot\n", encoding="utf-8")
    out["memory_blocks"] = {"claude": sync.claude_memory_block(p), "codex": sync.lead_memory_block(p, "codex"),
                            "dsh": sync.lead_memory_block(p, "dsh")}
    return _plain(out, {str(tmp_path): "<tmp>"})        # the hub and the tool homes are under it (conftest)


INSTALL_BASELINE = Path(__file__).resolve().parent / "data" / "vendor_baseline_install.json"
# environments a command can run in: which tool started it (#1199 PR 2 reads these from adapter fields)
LEAD_ENVS = {
    "plain": {}, "claude": {"CLAUDECODE": "1"}, "claude-entry": {"CLAUDE_CODE_ENTRYPOINT": "cli"},
    "codex-thread": {"CODEX_THREAD_ID": "t"}, "codex-ci": {"CODEX_CI": "1"}, "codex-sandbox": {"CODEX_SANDBOX": "x"},
    "codex-home-only": {"CODEX_HOME": "h", "CODEX_SQLITE_HOME": "h"}, "dsh": {"DSH_SESSION_ID": "d"},
    "claude-in-codex": {"CLAUDECODE": "1", "CODEX_THREAD_ID": "t"}, "dsh-in-claude": {"DSH_SESSION_ID": "d",
                                                                                     "CLAUDECODE": "1"},
    "named": {"CCX_LEAD": "codex", "CLAUDECODE": "1"},
}
SESSION_ENVS = {
    "none": {}, "claude": {"CLAUDE_CODE_SESSION_ID": "c"}, "codex": {"CODEX_THREAD_ID": "t"},
    "codex-old": {"CODEX_SESSION_ID": "s"}, "dsh": {"DSH_SESSION_ID": "d"},
    "claude+codex": {"CLAUDE_CODE_SESSION_ID": "c", "CODEX_THREAD_ID": "t"},
    "codex+dsh": {"CODEX_THREAD_ID": "t", "DSH_SESSION_ID": "d"},
    "claude+dsh": {"CLAUDE_CODE_SESSION_ID": "c", "DSH_SESSION_ID": "d"},
    "named": {"CCX_LEAD_SESSION": "n", "CLAUDE_CODE_SESSION_ID": "c"},
}
SESSION_VARS = ("CCX_LEAD_SESSION", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "DSH_SESSION_ID")


def install_snapshot(tmp_path: Path, monkeypatch) -> dict:
    """What `ccx setup` (--yes, and the plan shown off a terminal), `ccx doctor`'s login rows, `ccx sync`'s plan,
    `ccx agents`, the login evidence and the lead checks say, for the agents installed() made present. The fake CLIs
    answer `--version` and their login-status command; nothing else is started (sync, doctor and the selftest
    inside setup are stubbed; doctor is called on its own). Recorded from the code before #1199 PR 2:
    CCX_WRITE_VENDOR_BASELINE=1 python -m pytest -q tests/test_vendor_install.py -k baseline"""
    import contextlib
    import io
    from ccx import agents, doctor, setup, sync
    from ccx.commands import common
    from ccx.commands import install as inst
    from ccx.config import load_config, paths
    out: dict = {}
    p = paths()

    def setup_text(**kw) -> tuple[int, str]:
        buf = io.StringIO()
        with mock.patch.object(sys.stdin, "isatty", lambda: False), contextlib.redirect_stdout(buf):
            rc = setup.run(**kw)
        return rc, buf.getvalue()
    with mock.patch.object(sync, "sync_all", lambda _p, apply, parts: sync.Plan(apply=False)), \
            mock.patch.object(doctor, "doctor", lambda *a, **k: True), \
            mock.patch.object(setup, "cold_start", lambda w, p: w.say("  (notes scan stubbed)")), \
            mock.patch.object(inst, "cmd_selftest", lambda a: print(json.dumps({"selftest": []}))):
        rc, text = setup_text(yes=True, hub=str(p.hub))     # named: what CCX_HUB lends gets two lines more (#2107)
        out["setup_yes"] = {"rc": rc, "text": text}
        rc, text = setup_text(yes=False, hub=str(tmp_path / "plan-hub"))
        out["setup_plan"] = {"rc": rc, "text": text}

    def doctor_rows(env: dict) -> list[str]:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            doctor.doctor(paths())
        for k in env:
            monkeypatch.delenv(k)
        lines = buf.getvalue().splitlines()
        todo = lines.index("To do, in this order:") if "To do, in this order:" in lines else len(lines)
        return [x for x in lines[:todo] if " login " in x or " CLI" in x.split("  ")[0]] + lines[todo:]
    out["doctor_logged_in"] = doctor_rows({})
    out["doctor_logged_out"] = doctor_rows({"FAKE_CODEX_LOGIN": "Not logged in",
                                            "FAKE_CLAUDE_AUTH": json.dumps({"loggedIn": False})})
    plan = sync.sync_all(p, apply=False, parts=["skills", "memory", "hooks", "mcp"])
    out["sync_plan"] = {"actions": plan.actions, "warnings": plan.warnings}
    cfg = load_config(p)
    out["readiness"] = {a: {k: row[k] for k in ("installed", "logged_in", "login_state", "source", "why")}
                        for a, row in agents.readiness(p, cfg).items()}
    buf = io.StringIO()
    from ccx.cli import parse
    from ccx.commands.records import cmd_agents
    with contextlib.redirect_stdout(buf):
        cmd_agents(parse(["agents"]))
    out["agents"] = json.loads(buf.getvalue())

    for var in [k for k in os.environ if k.startswith(("CODEX_", "CLAUDE_CODE_", "CLAUDECODE", "DSH_", "CCX_LEAD"))]:
        monkeypatch.delenv(var, raising=False)
    out["lead_identity"] = {name: common.lead_identity(env, cfg) for name, env in LEAD_ENVS.items()}
    sessions = {}
    for name, env in SESSION_ENVS.items():
        for var in SESSION_VARS:
            monkeypatch.delenv(var, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        sessions[name] = {str(c): common.lead_session_id(c) for c in ("claude", "codex", "dsh", "user", None)}
    for var in SESSION_VARS:
        monkeypatch.delenv(var, raising=False)
    out["lead_session_id"] = sessions
    # this checkout's bundled skills and the temp folders by name, one kind of slash: the same file on every machine
    got = _plain(out, {str(tmp_path): "<tmp>", sys.executable: "<python>", str(FAKES): "<fakes>",
                       str(FAKES.parents[1]): "<repo>"})
    return json.loads(json.dumps(got, ensure_ascii=False).replace("\\\\", "/"))
