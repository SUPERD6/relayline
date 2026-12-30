- A `--check` that ends with exit code 0 now has three results instead of two: its tests ran, no test ran, or nothing in its
  output shows it. Only the first counts as passed. The other two are told as `unconfirmed`, everywhere alike: the receipt, the
  queue, `ccx q accept`, an automatic merge, the pages and MCP. The work is kept and not done again; `ccx verify <run> --ok 1`
  or an independent review that passed lets it go on. A command that does not say it runs tests is taken at its exit code, as
  before. Which common commands need a look, and how to make them show their tests: [docs/check-counts.md](docs/check-counts.md).
- `ccx q accept`: a joint check that ran no test, or does not show that one ran, no longer accepts a piece. The merge is taken
  back as after a failed check, the work stays on its branch, and what waits on it keeps waiting (#2314). Naming
  an `unverified` piece without `--check` still lands it in one step, unless its own check fails.
- A piece that was rejected and then done again is no longer released by such a check of the newer run.
- `ccx relay continue --check` exits 2 when its check is `unconfirmed`. No command or option was removed.
