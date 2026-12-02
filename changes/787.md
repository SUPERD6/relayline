- Docs, data: the "Round 5, dev set" table in `docs/measured.md` / `.zh.md` now shows r5g's cost per success ($0.131) and
  median wall (265 s) instead of "–", computed from the 20 published `r5g` rows of `bench/results/r5-dev.jsonl` with the
  same definition as the other cells (total spend of all rows / correct rows; median `wall_s` of all rows). The same
  values are in `ccx/data/measured.json` and `ccx/data/ability-seed.json` (display only; no routing code reads them).
  New `scripts/eval/r5_table_check.py` recomputes every cell of that table from the rows, and `tests/test_r5_table.py`
  checks the seed and `measured.json` against it. No result row, hash or golden file was changed; nothing was measured.
