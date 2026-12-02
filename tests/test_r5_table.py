"""#773: the "Round 5, dev set" cost and wall cells (docs/measured.md, ccx/data/measured.json,
ccx/data/ability-seed.json) equal what scripts/eval/r5_table_check.py computes from the published result rows
in bench/results/r5-dev.jsonl. The rows are only read here; nothing is measured."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("r5_table_check", ROOT / "scripts" / "eval" / "r5_table_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

CELLS = check.cells()
ARM = {"ccx": "ccx2"}  # measured.json calls the ccx -> Codex column "ccx"; the result rows call the arm "ccx2"


def test_r5g_cells_come_from_the_twenty_published_rows():
    c = CELLS[("r5g", "ccx2")]
    assert (c["ok"], c["n"], c["usd_per_success"], c["wall_median_s"]) == (18, 20, 0.131, 265)
    assert c["lines"] == (221, 240)  # the line range quoted in the note under the table in docs/measured*.md


def test_seed_cells_match_result_rows():
    seed = json.loads((ROOT / "ccx" / "data" / "ability-seed.json").read_text(encoding="utf-8"))["measurements"]
    seen = 0
    for s in seed:
        c = CELLS.get((s["id"], s["arm"]))
        if c is None:  # hc1, pg1, r4 are other task sets with their own files
            continue
        seen += 1
        assert (s["right"], s["usd_per_success"], s["wall_median_s"]) == \
            (f"{c['ok']}/{c['n']}", c["usd_per_success"], c["wall_median_s"]), s
    assert seen == 8


def test_measured_json_r5_cells_match_result_rows():
    m = json.loads((ROOT / "ccx" / "data" / "measured.json").read_text(encoding="utf-8"))
    table = next(t for t in m["tables"] if t["id"] == "r5")
    for r in table["rows"]:
        c = CELLS[(r["run"], ARM.get(r["arm"], r["arm"]))]
        assert (r["right"], float(r["usd_per_success"]), float(r["wall_median_s"])) == \
            (f"{c['ok']}/{c['n']}", c["usd_per_success"], c["wall_median_s"]), r
