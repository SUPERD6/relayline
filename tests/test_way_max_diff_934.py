"""#934: `ccx way` reads [review] max_diff_chars like the review of a plain `ccx run` (fake runner / no real CLI)."""
import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import config, ways  # noqa: E402
from ccx.commands import ways as way_cmd  # noqa: E402

FAKES = Path(__file__).resolve().parent / "fakes"


def _args(tmp_path):
    return argparse.Namespace(stats=False, brief=["do", "it"], brief_file=None, kind=None, with_="codex,claude",
                              risk="low", dry_run=False, caller="claude", cwd=str(tmp_path), check=None, yes=False,
                              label=None, force=True, days=90, include_evals=False)


def _run_way(tmp_path, monkeypatch, review_cfg, full=False):
    """Run cmd_way with ways.run replaced by a recorder; return the kwargs ways.run was called with (and, with
    full=True, also what cmd_way printed)."""
    monkeypatch.setenv("CCX_HUB", str(tmp_path / "hub"))
    monkeypatch.setenv("CCX_CONFIG", str(tmp_path / "user-config.toml"))
    for agent in ("codex", "claude"):                  # #1658: a way asks whether they are here; never the real CLI
        monkeypatch.setenv(f"CCX_{agent.upper()}_BIN", str(FAKES / f"fake_{agent}.py"))
    cfg = config.load_config(config.paths())
    if review_cfg is not None:
        cfg["review"] = {**cfg["review"], **review_cfg}
    seen, printed = {}, []

    def fake_run(p, brief, choice, **kw):
        seen.update(kw)
        return {"state": "done"}

    monkeypatch.setattr(way_cmd, "load_config", lambda p=None: cfg)
    monkeypatch.setattr(way_cmd, "_candidates", lambda *a, **k: ["codex", "claude"])
    monkeypatch.setattr(way_cmd, "_out", printed.append)
    monkeypatch.setattr(ways, "run", fake_run)
    assert way_cmd.cmd_way(_args(tmp_path)) == 0
    return (seen, printed[0]) if full else seen


def test_default_config_still_12000(tmp_path, monkeypatch):
    assert _run_way(tmp_path, monkeypatch, None)["max_diff"] == 12000


def test_ways_run_own_default_is_unchanged():
    import inspect
    assert inspect.signature(ways.run).parameters["max_diff"].default == 12000


def test_configured_max_diff_chars_reaches_ways_run(tmp_path, monkeypatch):
    assert _run_way(tmp_path, monkeypatch, {"max_diff_chars": 3456})["max_diff"] == 3456


@pytest.mark.parametrize("value", ["lots", "12k", "", None, [3]])
def test_unreadable_value_falls_back_to_12000_and_says_so(tmp_path, monkeypatch, value):
    seen, out = _run_way(tmp_path, monkeypatch, {"max_diff_chars": value}, full=True)
    assert seen["max_diff"] == 12000
    assert out["state"] == "done"                      # it still runs
    assert out["note"] == f"[review] max_diff_chars is {value!r}, not a whole number: used 12000"


@pytest.mark.parametrize("review_cfg", [None, {"max_diff_chars": 3456}, {"max_diff_chars": "3456"}])
def test_readable_value_adds_no_note(tmp_path, monkeypatch, review_cfg):
    seen, out = _run_way(tmp_path, monkeypatch, review_cfg, full=True)
    assert out == {"state": "done"}                    # no new key when the value reads fine
    assert seen["max_diff"] == (3456 if review_cfg else 12000)
