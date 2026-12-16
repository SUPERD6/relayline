"""#1199: with Claude Code and Codex both installed nothing changes; with other sets of agent CLIs, nothing ccx
says or offers names one that is not installed. Fakes only; no CLI is started (tests/vendor_combo.py)."""
import json
import os
from unittest import mock

import pytest

from vendor_combo import BASELINE, installed, snapshot

TOOLS = ("codex", "claude", "gemini")


def test_both_installed_matches_the_baseline(tmp_path, monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    got = snapshot(tmp_path, monkeypatch)
    if os.environ.get("CCX_WRITE_VENDOR_BASELINE") == "1":
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        with open(BASELINE, "w", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(got, ensure_ascii=False, indent=1) + "\n")
    want = json.loads(BASELINE.read_text(encoding="utf-8"))
    for key in want:
        assert got.get(key) == want[key], key
    assert got == want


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
    from ccx import quota
    from ccx.cli import parse
    from ccx.commands.delegation import cmd_quota
    with mock.patch.object(quota, "_probe_agent", lambda _p, agent: {"agent": agent, "readings": 3}):
        assert cmd_quota(parse(["quota", "--refresh", "--probe"])) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["probe_readings"] == 0 and "claude" not in out["refresh"]
