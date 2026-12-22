- `ccx agents --now` says which AI can take work now: one line per installed tool with its version, login, quota and
  models, each with its source and time, and who to give work to, with a reason (`--json` for the rows, `--refresh`
  to renew old quota readings first). It asks no model without `--refresh`, and an unknown quota is never taken as
  quota left. `ccx/available.py` is the one place for this: `ccx doctor` asks the tools for their version and login
  through it, and the "quota is tight" line of routing and the page's reading of quota windows are shared with it.
  Plain `ccx agents`, `doctor`, `quota` and `route` print what they printed before.
