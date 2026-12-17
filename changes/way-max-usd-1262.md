- `ccx way --preset NAME --yes --max-usd USD` caps the whole pipeline from the first stage on (#1262), the way
  `ccx resume w-<id> --max-usd` already did later: 0 means no cap, it beats `[run] max_usd`, it is kept in the
  pipeline's record as `--max-usd on ccx way` and `ccx resume` goes on under it. Without `--yes`, the preview (and
  `--dry-run`) now shows the cap and where it comes from, when there is one. `--max-usd` without `--preset` is refused
  with a reason instead of being ignored. For a pipeline an infinite cap (from the option or `[run] max_usd`) is refused
  like a negative one or NaN, instead of being written as `Infinity` into its record. A cap reached inside a stage no
  longer says it came from `[run] max_usd`. Without the option and without a configured cap nothing changes. Docs: [pipeline](docs/pipeline.md).
