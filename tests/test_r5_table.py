"""#773: the "Round 5, dev set" cost and wall cells (docs/measured.md, ccx/data/measured.json,
ccx/data/ability-seed.json) equal what scripts/eval/r5_table_check.py computes from the published result rows
in bench/results/r5-dev.jsonl. The rows are only read here; nothing is measured."""
from __future__ import annotations

import importlib.util
import json
import re
import statistics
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
    assert c["lines"][1] - c["lines"][0] + 1 == c["n"]  # the 20 rows are one contiguous block


def test_note_under_the_table_quotes_the_rows_it_is_computed_from():
    """Both docs state the row range, the sum / count of the cost, the median wall and the two table cells."""
    c = CELLS[("r5g", "ccx2")]
    rows = [json.loads(x) for x in (ROOT / "bench" / "results" / "r5-dev.jsonl").read_text(
        encoding="utf-8").splitlines() if x.strip()]
    r5g = [r for r in rows if r["tag"] == "r5g"]
    spend = round(sum(r["usd"] for r in r5g), 3)
    wall = statistics.median(r["wall_s"] for r in r5g)
    for name, start in (("measured.md", "r5g's cost and wall ("), ("measured.zh.md", "r5g 的成本和用时（")):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        note = text[text.index(start):]
        note = note[:note.index("r6a ")]
        lo, hi = re.search(r"(\d+)–(\d+)", note).groups()  # "221–240"
        assert (int(lo), int(hi)) == c["lines"], name
        total, count, quotient = re.search(r"(\d+\.\d+) / (\d+) = (\d+\.\d+)", note).groups()
        assert (float(total), int(count)) == (spend, c["ok"]), name
        assert float(quotient) == round(spend / c["ok"], 4), name
        assert float(re.search(r"(\d+\.\d+) (?:s|秒)[)）]", note).group(1)) == wall, name
        assert f"${c['usd_per_success']}" in note and f"{c['wall_median_s']} " in note, name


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


def test_r6a_is_three_groups_of_ten_told_apart_by_lead_pick():
    """#788: the rows of `ccx2` and `ccx2@auto-medium` both say arm "ccx2"; `lead_pick == "auto"` splits them."""
    got = {arm: CELLS[("r6a", arm)] for arm in ("ccx2", "ccx2@auto", "ccx2nc")}
    assert {arm: (c["n"], c["ok"], c["usd_per_success"]) for arm, c in got.items()} == {
        "ccx2": (10, 9, 0.113), "ccx2@auto": (10, 9, 0.167), "ccx2nc": (10, 9, 0.101)}
    assert sorted(a for t, a in CELLS if t == "r6a") == ["ccx2", "ccx2@auto", "ccx2nc"]
    assert (min(c["lines"][0] for c in got.values()), max(c["lines"][1] for c in got.values())) == (261, 290)
    rows = [json.loads(x) for x in (ROOT / "bench" / "results" / "r5-dev.jsonl").read_text(
        encoding="utf-8").splitlines() if x.strip()]
    r6a = [r for r in rows if r["tag"] == "r6a"]
    assert len(r6a) == 30 and sum(1 for r in r6a if r["arm"] == "ccx2") == 20  # by `arm` alone: 20 + 10
    assert {r["tag"] for r in rows if "lead_pick" in r} == {"r6a"}  # why no other group changes


def test_docs_say_r6a_arms_share_a_name_and_the_median_kind():
    for name in ("measured.md", "measured.zh.md"):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        note = text[text.index("r6a 运行" if name.endswith("zh.md") else "run r6a"):]
        note = note[:note.index("r5-dev-summary.json")]
        assert "lead_pick" in note and "187.2" in note and "#809" in note, name
        assert "201.1" in note and "2026-12-02" in note, name  # the old number only as the dated correction


def test_r6a_auto_wall_median_in_every_doc_is_recomputed_from_the_rows():
    """#809: the ordinary median (even n: mean of the two middle values) of the auto arm's 10 `wall_s`, not the
    summary's upper median (sorted index n // 2). Every doc that quotes it must carry exactly the recomputed number."""
    rows = [json.loads(x) for x in (ROOT / "bench" / "results" / "r5-dev.jsonl").read_text(
        encoding="utf-8").splitlines() if x.strip()]
    auto = [r["wall_s"] for r in rows if r["tag"] == "r6a" and r["arm"] == "ccx2" and r.get("lead_pick") == "auto"]
    assert len(auto) == 10
    med = statistics.median(auto)
    upper = sorted(auto)[len(auto) // 2]
    assert (med, upper) == (187.2, 201.1)  # they differ, which is why the docs must say which one
    for name, pat in (("README.md", r"median wall (\d+\.\d+) s"), ("docs/features.md", r"median wall (\d+\.\d+) s"),
                      ("README.zh.md", r"墙钟中位 (\d+\.\d+) 秒"), ("docs/features.zh.md", r"墙钟中位 (\d+\.\d+) 秒"),
                      ("docs/measured.md", r"median wall\s+of the auto arm (\d+\.\d+) s"),
                      ("docs/measured.zh.md", r"auto 组墙钟中位 (\d+\.\d+) 秒")):
        text = (ROOT / name).read_text(encoding="utf-8")
        found = re.findall(pat, text)
        assert found == [str(med)], (name, found)


def test_201_1_survives_only_in_the_correction_note_and_the_history():
    """#809: the upper median must not come back in another form (a parenthesis, a new table): in tracked *.md and
    ccx/data/*.json, 201.1 as a number is allowed only in the two measured pages (the dated correction), bench/, changes/ and
    the two files a release folds changes/ into (CHANGELOG.md, docs/DECISIONS.md)."""
    import subprocess
    files = subprocess.run(["git", "ls-files", "*.md", "ccx/data/*.json"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    allowed = ("docs/measured.md", "docs/measured.zh.md")
    hits = []
    for f in files:
        if f in allowed or f.startswith(("changes/", "bench/")) or f in ("CHANGELOG.md", "docs/DECISIONS.md"):
            continue
        text = (ROOT / f).read_text(encoding="utf-8")
        if re.search(r"(?<![\d.])201\.1(?!\d)", text):
            hits.append(f)
    assert hits == []
    for f in allowed:  # and there only once, in the correction sentence
        assert len(re.findall(r"(?<![\d.])201\.1(?!\d)", (ROOT / f).read_text(encoding="utf-8"))) == 1, f
