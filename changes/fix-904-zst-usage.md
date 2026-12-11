- `ccx report`, `ccx stats --summary`, the `ccx lead` list and `ccx trial report` now count Codex's compressed session
  files (`rollout-*.jsonl.zst`) when the machine can decode zstd (Python 3.14+ or Node 22.15+), so a 30- or 90-day
  window can show more tokens and AE$ than before. Each file is decoded once and its usage cached in
  `<hub>/ccx/codex-zst-usage/`. Experimental; `CCX_ZSTD_DECODER=none` switches it off. Hooks and other readers do not
  decode. (#904)
- A trial report made after a Codex lead's session had been compressed left that delegated run out, or missed that
  lead usage, which favoured delegation. Those runs are measured again; one whose compressed lead session is not read
  in full stays under `unmeasured`.
