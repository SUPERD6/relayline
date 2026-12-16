"""#1199: which agent CLIs a machine has, set per test, and the outputs that depend on it.

`installed(monkeypatch, names)` makes exactly `names` look installed (each on its fake CLI) and every other agent
look absent, even on a machine that has the real CLIs on PATH. `snapshot()` collects, in one process, what routing,
quota refresh, the memory blocks `ccx sync` writes and the page's switch-lead buttons say. With Claude Code and
Codex both installed it must equal tests/data/vendor_baseline_both.json, recorded from the code before #1199 (the
first commit of that PR): people who have both see no change. Record again only for a change meant to alter it:
CCX_WRITE_VENDOR_BASELINE=1 python -m pytest -q tests/test_vendor_combos.py -k baseline"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

FAKES = Path(__file__).resolve().parent / "fakes"
BASELINE = Path(__file__).resolve().parent / "data" / "vendor_baseline_both.json"
LEAD_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CCX_LEAD", "DSH_SESSION_ID")


def installed(monkeypatch, names) -> None:
    """Only `names` are installed: find_bin answers from this list in every module that imported it by name."""
    names = tuple(names)
    import ccx.cli  # noqa: F401 — load the modules first, so each `from .runners import find_bin` is there to patch

    def find_bin(agent: str):
        return str(FAKES / f"fake_{agent}.py") if agent in names else None
    for mod in [m for k, m in list(sys.modules.items()) if k == "ccx" or k.startswith("ccx.")]:
        if getattr(mod, "find_bin", None) is not None:
            monkeypatch.setattr(mod, "find_bin", find_bin, raising=False)
    for agent in ("codex", "claude", "gemini", "dsh"):
        monkeypatch.delenv(f"CCX_{agent.upper()}_BIN", raising=False)
    # no lead tool around (run as CI does), no A/B sample, no probe of a real quota
    for var in LEAD_VARS:
        monkeypatch.delenv(var, raising=False)
    for var in [k for k in os.environ if k.startswith("CODEX_") and k not in ("CODEX_HOME", "CODEX_SQLITE_HOME")]:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CCX_AB_RATE", "0")
    monkeypatch.setenv("CCX_NO_QUOTA_PROBE", "1")
    monkeypatch.setenv("CCX_NO_BENCH_REFRESH", "1")


def _plain(value, swaps: dict[str, str]):
    """JSON-safe, with this test's temporary paths replaced by names."""
    text = json.dumps(value, ensure_ascii=False, sort_keys=False, default=str)
    for path, name in swaps.items():
        for form in (path, path.replace("\\", "/"), json.dumps(path)[1:-1]):
            text = text.replace(form, name)
    return json.loads(text)


def snapshot(tmp_path: Path, monkeypatch, callers=("claude", "codex", "user"),
             switches=(("codex", "claude"), ("claude", "codex"))) -> dict:
    """What a person sees, for the agents installed() made present. Nothing here starts a CLI. `callers`: the
    leads routing is asked for; `switches`: (from, to) handoffs, each in its own project, whose switch-lead
    buttons are read."""
    from ccx import agents, config, quota, sync, ui
    from ccx import project as proj
    from ccx.cli import parse
    from ccx.commands.common import resolve
    from ccx.commands.delegation import _route
    from ccx.config import load_config, paths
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
    with mock.patch.object(quota, "_probe_agent", fake_probe):
        refreshed = quota.refresh(p)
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
    out["memory_blocks"] = {"claude": sync.claude_memory_block(p), "codex": sync.codex_memory_block(p),
                            "dsh": sync.lead_memory_block(p, "dsh")}
    return _plain(out, {str(tmp_path): "<tmp>"})        # the hub and the tool homes are under it (conftest)
