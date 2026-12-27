- `ccx uninstall` says what it leaves: your hub with the record of every job and the shared memory, copies of your settings, files
  that are empty now, the `.ccx` folders and working copies in projects, the plugin and the program itself, each with where it is and how
  to remove it. It still deletes none of them.
- `ccx setup` says beside the first job to try that a job that may change files asks you once for each project, and names
  `ccx uninstall --apply`, not the dry run, as what takes its changes out again. The questions page explains both.
- A skill link ccx made that leads elsewhere by now still stays when ccx is uninstalled; the folder `ccx skills install --replace` put
  aside for it is named too (Refs #2150).
