- The file with each project's autonomy level (`<hub>/ccx/autonomy.json`): when it is there but cannot be read, ccx takes
  each project as L0 (propose only) and says so, instead of going on with the default level. `ccx autonomy set` writes the
  file in one step under a lock, and writes nothing while the file is damaged: the levels of the other projects stay in it
  to be put right. One entry ccx cannot read counts as L0 for that project only. `ccx doctor` has a row for both.
- Grants: a last line of `grants.jsonl` that was cut off while it was written (a full disk, a crash) no longer stops every
  `--approved` run. The next one moves it to `grants-cut-off.jsonl`, says so and goes on with the records before it; an
  open grant the cut-off line could belong to has to be asked for again. A damaged line before the last still refuses all of
  them, and `ccx doctor` names it.
