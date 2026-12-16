- `ccx way --preset NAME --dry-run` (experimental, effect Unknown; #917): preview a fixed pipeline
  plan → build → review → docs from the new `[presets]` table (built in: `code`, `full`; neither names a vendor). It
  prints who would do each stage, where that choice came from (the preset's `use`, your `[roles]` entry of the stage's
  name, or the default), what stops it from starting (a missing CLI, a provider variable, a daily budget,
  `security.allowed_models`, not a git repository) and a cost warning. No agent is started. Running a preset is not
  built yet: without `--dry-run` nothing happens. `--risk`, `--with` and `--stats` can't be combined with it. `ccx way`
  without `--preset` prints what it did before.
