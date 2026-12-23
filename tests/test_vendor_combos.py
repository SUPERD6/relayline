"""#1199: with Claude Code and Codex both installed nothing changes; with other sets of agent CLIs, nothing ccx
says or offers names one that is not installed. Fakes only; no CLI is started (tests/vendor_combo.py)."""
import json
import os
import time
import tomllib
from unittest import mock

import pytest

from vendor_combo import BASELINE, FROZEN_PRIORS, added_since, cheaper, installed, only_recorded, snapshot

TOOLS = ("codex", "claude", "gemini")


def test_both_installed_matches_the_baseline(tmp_path, monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    got = snapshot(tmp_path, monkeypatch)
    if os.environ.get("CCX_WRITE_VENDOR_BASELINE") == "1":
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        with open(BASELINE, "w", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(got, ensure_ascii=False, indent=1) + "\n")
    want = json.loads(BASELINE.read_text(encoding="utf-8"))
    got = only_recorded(got, added_since(want))           # a tool added later is not in the recording (#1253)
    for key in want:
        assert got.get(key) == want[key], key
    assert got == want


def test_the_baseline_does_not_depend_on_the_day_or_the_prices(tmp_path, monkeypatch):
    """A later day or a price update in the real priors file must not fail the baseline: the snapshot pins
    task-routing to tests/data/vendor_priors.toml and a fixed day, so it is compared as it is (#1227 review)."""
    want = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert "days old" not in json.dumps(want)                       # the pinned day: no "priors are N days old"
    assert want["resolve"]["user:difficulty"]["route"]["rung"]      # the rung and the way are compared, not dropped
    assert want["ccx_route"]["--b 4 --lead claude:opus:max --lead-ctx 1000"]["choice"]["recommend"]
    installed(monkeypatch, ("codex", "claude"))
    later = time.time() + 400 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    real_load = tomllib.load

    def updated_prices(fh):                                         # the real file, once codex got 100x cheaper
        got = real_load(fh)
        return cheaper(got, "codex") if "rungs" in got else got
    monkeypatch.setattr(tomllib, "load", updated_prices)
    assert only_recorded(snapshot(tmp_path, monkeypatch), added_since(want)) == want


def test_a_different_pick_fails_the_baseline(tmp_path, monkeypatch):
    """The other way round: prices that make task-routing pick another agent give another snapshot, so the
    baseline test would fail if routing changed whom people with both tools get."""
    want = json.loads(BASELINE.read_text(encoding="utf-8"))
    picked = want["resolve"]["user:difficulty"]["kwargs"]["to"]
    other = "codex" if picked == "claude" else "claude"
    installed(monkeypatch, ("codex", "claude"))
    got = snapshot(tmp_path, monkeypatch, priors=cheaper(FROZEN_PRIORS, other))
    assert got["resolve"]["user:difficulty"]["kwargs"]["to"] == other
    assert got["resolve"] != want["resolve"] and got != want


def test_the_quota_readers_are_the_old_constant():
    """config.AGENTS ("wired for shared memory") is still imported; it names the adapters ccx reads quota for."""
    from ccx import agents, config
    assert config.AGENTS == agents.quota_readers() == agents.auto_routed() == ("codex", "claude")


COMBOS = {
    "codex+gemini": ("codex", "gemini"),
    "claude+gemini": ("claude", "gemini"),
    "codex": ("codex",),
    "claude": ("claude",),
    "gemini": ("gemini",),
}


def _seen(tmp_path, monkeypatch, have):
    installed(monkeypatch, have)
    leads = [a for a in ("claude", "codex") if a in have]
    switches = [(next(by for by in ("claude", "codex") if by != to), to) for to in leads]
    snap = snapshot(tmp_path, monkeypatch, callers=(*leads, "user"), switches=switches)
    return snap


def _text(snap, have) -> str:
    """Everything a person reads, minus the lists of every adapter (names, leads), the `ccx peek` line every memory
    block carries (that command's own choices) and the lead the second `ccx route` names on purpose."""
    from ccx.sync import SHARED_LINE
    keep = {k: v for k, v in snap.items() if k not in ("names", "config_agents", "leads")}
    keep["ccx_route"] = {k: v for k, v in keep["ccx_route"].items() if "--lead" not in k}
    keep["quota_view"] = [row for row in keep["quota_view"] if row["reader"]]     # rows ccx can read
    keep["lead_switch"] = {to: sw["buttons"] for to, sw in keep["lead_switch"].items()}
    # ccx sync writes a lead's block only when that lead is installed (memory_targets), and dsh's is generic
    keep["memory_blocks"] = {a: b for a, b in keep["memory_blocks"].items() if a in have}
    return json.dumps(keep, ensure_ascii=False).replace(json.dumps(SHARED_LINE, ensure_ascii=False)[1:-1], "")


@pytest.mark.parametrize("combo", list(COMBOS))
def test_nothing_names_an_agent_that_is_not_installed(tmp_path, monkeypatch, capsys, combo):
    have = COMBOS[combo]
    snap = _seen(tmp_path, monkeypatch, have)
    text = _text(snap, have)
    err = capsys.readouterr().err
    for absent in (t for t in TOOLS if t not in have):
        assert absent not in text.lower(), (absent, text)
        assert absent not in err.lower(), (absent, err)
    readers = [a for a in ("claude", "codex") if a in have]
    assert snap["quota_refresh"]["probed"] == readers           # no probe of what is not there, no warning
    assert all(row["agent"] in have for row in snap["quota_view"] if row["reader"])


@pytest.mark.parametrize("combo,picked,note", [
    ("codex+gemini", "codex", "--to gemini"),
    ("claude+gemini", "claude", "--to gemini"),
    ("codex", "codex", None),
    ("claude", "claude", None),
    ("gemini", "gemini", "only gemini installed"),
])
def test_auto_picks_an_installed_agent_and_says_how_to_name_the_other(tmp_path, monkeypatch, combo, picked, note):
    snap = _seen(tmp_path, monkeypatch, COMBOS[combo])
    for key, r in snap["resolve"].items():
        assert r["kwargs"]["to"] == picked, (key, r)
        assert r["route"].get("auto_note", None) is None if note is None else note in r["route"]["auto_note"], key
    for args, out in snap["ccx_route"].items():
        if "--lead" in args:
            continue
        assert (out.get("auto_note") is None) if note is None else note in out["auto_note"], args
    if note == "--to gemini":
        assert "ccx roles set build gemini:auto" in snap["resolve"]["user:keywords"]["route"]["auto_note"]


def test_with_both_and_gemini_nothing_changes_and_no_hint(tmp_path, monkeypatch):
    """Gemini beside both: --to auto never picks it (it cannot read its quota) and adds no line (#1199 tradeoff 1)."""
    installed(monkeypatch, ("codex", "claude", "gemini"))
    snap = snapshot(tmp_path, monkeypatch)
    want = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert snap["resolve"] == want["resolve"]
    assert snap["memory_blocks"] == want["memory_blocks"]
    assert snap["lead_switch"] == want["lead_switch"]


def test_memory_blocks_name_only_installed_partners(tmp_path, monkeypatch):
    blocks = _seen(tmp_path, monkeypatch, ("codex", "gemini"))["memory_blocks"]
    assert "- 学到长期有效、其他工具 也该知道的事实/偏好" in blocks["codex"]
    assert "- 把子任务派出去：按 agent-delegate 技能做。\n" in blocks["codex"]
    assert "派给 另一家" in blocks["dsh"]                    # dsh's block keeps its generic words


def test_switch_lead_buttons_only_for_installed_leads(tmp_path, monkeypatch):
    sw = _seen(tmp_path, monkeypatch, ("codex", "gemini"))["lead_switch"]
    assert sw["codex"]["buttons"] == []                       # Claude Code is not installed, gemini cannot lead
    (tmp_path / "b").mkdir()
    sw = _seen(tmp_path / "b", monkeypatch, ("codex", "claude", "dsh"))["lead_switch"]
    assert [b[0] for b in sw["claude"]["buttons"]] == ["b_cont_codex", "b_cont_dsh"]


@pytest.mark.parametrize("have", [("codex", "gemini"), ("gemini",)])
def test_quota_refresh_probe_without_claude(tmp_path, monkeypatch, capsys, have):
    """`ccx quota --refresh --probe` read the Claude row by key: no Claude Code installed, it raised KeyError."""
    installed(monkeypatch, have)
    from ccx import quotaprobe
    from ccx.cli import parse
    from ccx.commands.delegation import cmd_quota
    with mock.patch.object(quotaprobe, "_probe_agent", lambda _p, agent: {"agent": agent, "readings": 3}):
        assert cmd_quota(parse(["quota", "--refresh", "--probe"])) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["probe_readings"] == 0 and "claude" not in out["refresh"]


@pytest.mark.parametrize("have,caller,to,same", [
    (("claude",), "claude", "claude", True),           # one tool: --to auto asks the lead's own vendor
    (("codex", "claude"), "claude", "codex", False),   # both: the other one, no note
    (("codex",), "user", "codex", False),              # a person at a terminal has no vendor of their own
])
def test_ask_says_when_the_opinion_is_the_same_vendors(monkeypatch, capsys, have, caller, to, same):
    installed(monkeypatch, have)
    from ccx.cli import parse
    from ccx.commands import delegation
    seen = {}

    def fake_run(req, p):
        seen["to"] = req.to
        return {}
    monkeypatch.setattr(delegation, "run", fake_run)
    monkeypatch.setattr(delegation, "compact", lambda rec: {"ok": True, "agent": seen["to"]})
    assert delegation.cmd_ask(parse(["ask", "--from", caller, "is this right?"])) == 0
    cap = capsys.readouterr()
    out = json.loads(cap.out)
    assert seen["to"] == to
    assert ("note" in out) is same and ("same vendor as you" in cap.err) is same
    if same:
        assert "not another vendor's" in out["note"]


def test_refresh_still_reports_codex_readings_on_disk_without_its_cli(monkeypatch, capsys):
    """Codex's desktop app writes session files with no `codex` command on PATH: a current reading is still reported
    as before; only a probe, which needs the CLI, is skipped (#1227 review)."""
    import time
    from datetime import datetime, timezone
    from pathlib import Path
    from ccx import quota, quotaprobe
    from ccx.config import paths
    installed(monkeypatch, ("claude",))
    now = time.time()
    f = Path(os.environ["CODEX_HOME"]) / "sessions" / time.strftime("%Y/%m/%d") / "rollout-quota.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"timestamp": datetime.fromtimestamp(now - 60, timezone.utc).isoformat(),
                             "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"primary": {
                                 "used_percent": 30, "window_minutes": 300, "resets_at": int(now + 3600)}}}}) + "\n",
                 encoding="utf-8")
    probed = []
    with mock.patch.object(quotaprobe, "_probe_agent", lambda _p, agent: probed.append(agent) or {"agent": agent}):
        out = quotaprobe.refresh(paths())
    assert out["codex"]["source"] == "session_files" and out["codex"]["readings"] == 1
    assert probed == ["claude"]
    assert "codex: primary 30%" in quota.summary(paths())
    f.unlink()                                                  # no reading and no CLI: nothing at all
    with mock.patch.object(quotaprobe, "_probe_agent", lambda _p, agent: probed.append(agent) or {"agent": agent}):
        out = quotaprobe.refresh(paths(), ["codex"])
    assert out == {} and "codex" not in capsys.readouterr().err


@pytest.mark.parametrize("have", [(), *COMBOS.values()])
def test_routing_never_hands_task_routing_an_empty_list(tmp_path, monkeypatch, have):
    """learn.pick raises "no rungs available" on []: Gemini CLI alone used to reach it (#1227 review)."""
    installed(monkeypatch, have)
    from ccx import learn
    real = learn.pick

    def pick(p, b, agents, *args, **kw):
        assert agents, "learn.pick got no agents"
        return real(p, b, agents, *args, **kw)
    monkeypatch.setattr(learn, "pick", pick)
    snapshot(tmp_path, monkeypatch, callers=("user",), switches=())


def _agy_rows(rows=("T1", "T2", "T3", "T4")):
    """Give antigravity (it ships no model, needs_tier_model) a model in the person's tiers.toml for `rows`."""
    from ccx.config import paths
    f = paths().state / "tiers.toml"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("".join(f'[tiers.{t}]\nantigravity = {{ model = "agy-test-model", effort = "default" }}\n'
                         for t in rows), encoding="utf-8")


def _notes(snap) -> str:
    return json.dumps([r["route"].get("auto_note") for r in snap["resolve"].values()]
                      + [out.get("auto_note") for out in snap["ccx_route"].values()])


@pytest.mark.parametrize("have", [("codex", "antigravity"), ("claude", "antigravity"), ("antigravity",)])
def test_agy_without_a_model_is_neither_picked_nor_suggested(tmp_path, monkeypatch, have):
    """#1204 x #1199: installed but no model in the tiers table, `--to auto` does not pick antigravity and no line
    tells the person to use it (the same as agents.has_model everywhere else)."""
    snap = _seen(tmp_path, monkeypatch, have)
    for key, r in snap["resolve"].items():
        assert r["kwargs"]["to"] != "antigravity", (key, r)
    for args, out in snap["ccx_route"].items():
        assert out.get("to") != "antigravity", (args, out)
    assert "antigravity" not in _notes(snap)


@pytest.mark.parametrize("have,picked,note", [
    (("codex", "antigravity"), "codex", "--to antigravity"),
    (("claude", "antigravity"), "claude", "--to antigravity"),
    (("antigravity",), "antigravity", "only antigravity installed"),
])
def test_agy_with_a_model_follows_the_rules(tmp_path, monkeypatch, have, picked, note):
    _agy_rows()
    snap = _seen(tmp_path, monkeypatch, have)
    for key, r in snap["resolve"].items():
        assert r["kwargs"]["to"] == picked, (key, r)
        assert note in r["route"]["auto_note"], key
    for args, out in snap["ccx_route"].items():
        if "--lead" not in args:
            assert note in out["auto_note"], args
    # task-routing has no price rows for antigravity: with --b, alone it is picked by tier, not by failing
    unrated = snap["resolve"]["user:difficulty"]["route"].get("unrated", "")
    assert ("no price rows for antigravity" in unrated) is (picked == "antigravity")


def test_refresh_says_why_an_old_codex_reading_was_not_refreshed(monkeypatch, capsys):
    """No `codex` command and only an old reading on disk: `ccx quota --refresh` cannot refresh it and says so in a
    line, instead of leaving the old number looking refreshed (#1227 review)."""
    from datetime import datetime, timezone
    from pathlib import Path
    from ccx import quotaprobe
    from ccx.config import paths
    installed(monkeypatch, ("claude",))
    now = time.time()
    f = Path(os.environ["CODEX_HOME"]) / "sessions" / time.strftime("%Y/%m/%d") / "rollout-old.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"timestamp": datetime.fromtimestamp(now - 3 * 3600, timezone.utc).isoformat(),
                             "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"primary": {
                                 "used_percent": 30, "window_minutes": 300, "resets_at": int(now + 3600)}}}}) + "\n",
                 encoding="utf-8")
    probed = []
    with mock.patch.object(quotaprobe, "_probe_agent", lambda _p, agent: probed.append(agent) or {"agent": agent}):
        out = quotaprobe.refresh(paths(), ["codex"])
    err = capsys.readouterr().err
    assert probed == [] and "no `codex` command on PATH" in err and "not refreshed this time" in err
    assert "not refreshed this time" in out["codex"]["skipped"]


def test_probe_without_claude_code_reads_nothing(monkeypatch):
    """`ccx quota --probe` (the legacy option) probes Claude Code; not installed, it reads nothing and does not
    raise KeyError (#1199: refresh no longer probes a tool that is not there)."""
    from ccx import quotaprobe
    from ccx.config import paths
    installed(monkeypatch, ("codex",))
    with mock.patch.object(quotaprobe, "_probe_agent", lambda _p, agent: {"agent": agent, "readings": 3}):
        assert quotaprobe.probe(paths()) == 0
