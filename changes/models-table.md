- `ccx models` (experimental): which model each tool runs, and changing it without a new ccx. `ccx models use NEW --for
  OLD` runs NEW wherever the tiers, the routing table, `[review] by` or `also`, or a provider name OLD, `ccx models
  back` takes the last change back. Kept in `<hub>/ccx/models.json`; without it nothing changes. A price nobody has published yet
  stays unknown. `security.allowed_models` still decides what may be used.
