"""#1199: with Claude Code and Codex both installed nothing changes; with other sets of agent CLIs, nothing ccx
says or offers names one that is not installed. Fakes only; no CLI is started (tests/vendor_combo.py)."""
import json
import os

from vendor_combo import BASELINE, installed, snapshot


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
