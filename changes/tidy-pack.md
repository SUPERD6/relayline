- `ccx project prune --apply` puts old handoffs and reports into one pack, `.ccx/archives/tidy-<date>.zip`, instead of
  moving them one by one. The pack is read back and compared before an original is removed, only its owner can read it
  (Windows: as the folder allows), and it stays out of git. `ccx project prune --restore <pack>` gives the files back and never writes over one.
- `ccx project prune --run-output` (with `--apply`) also packs what the tools of old finished runs printed
  (`events.N.log`, `stderr.N.log`) in each run's folder; `--restore <run id>` brings it back, and the workbench says so.
  Records, costs, verdicts and undo copies are not touched. Without `--run-output` nothing changes here: the preview lists it.
