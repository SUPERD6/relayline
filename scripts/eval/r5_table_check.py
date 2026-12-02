"""Recompute the "Round 5, dev set" cells of docs/measured.md from the published result rows.

Reads bench/results/r5-dev.jsonl only (never writes it, costs $0, runs nothing). The definition is the one every
cost and wall cell of that table uses (#773):

  cost per success = sum of `usd` over ALL rows of the (tag, arm), failed rows included, / rows with `ok` true
  wall median      = median of `wall_s` over ALL rows of the (tag, arm)

Both are rounded the way the table writes them, half up (r5f's 266.5 s is written 267): $ to 3 decimals, seconds to a whole
number.
Run `python scripts/eval/r5_table_check.py` to print the cells and the line numbers of the rows behind each.
"""
from __future__ import annotations

import json
import statistics
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROWS = ROOT / "bench" / "results" / "r5-dev.jsonl"


def _half_up(x: float, places: int) -> float:
    return float(Decimal(repr(x)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def cells(path: Path = ROWS) -> dict[tuple[str, str], dict]:
    """(tag, arm) -> {n, ok, usd_per_success, wall_median_s, lines}; `lines` are 1-based file lines."""
    groups: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            row = json.loads(line)
            # r6a writes `ccx2` as the arm of two groups (plain, and lead_pick "auto" = the summary's `ccx2@auto-medium`):
            # `lead_pick` tells them apart (#788). No other tag has the field, so no other group changes.
            # The display name carries only `@auto`, not `lead_effort`; today there is just `auto-medium`. If another
            # effort ever appears, two groups would be merged here and this key must change.
            arm = row["arm"] + ("@auto" if row.get("lead_pick") == "auto" else "")
            groups.setdefault((row["tag"], arm), []).append((no, row))
    out = {}
    for key, rows in groups.items():
        ok = sum(1 for _, r in rows if r["ok"])
        usd = sum(r["usd"] for _, r in rows)
        out[key] = {"n": len(rows), "ok": ok,
                    "usd_per_success": _half_up(usd / ok, 3) if ok else None,
                    "wall_median_s": int(_half_up(statistics.median(r["wall_s"] for _, r in rows), 0)),
                    "lines": (rows[0][0], rows[-1][0])}
    return out


def main() -> int:
    for (tag, arm), c in sorted(cells().items()):
        print(f"{tag:4} {arm:9} right {c['ok']}/{c['n']}  ${c['usd_per_success']}  {c['wall_median_s']} s"
              f"  lines {c['lines'][0]}-{c['lines'][1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
