- **`ccx run`, `resume`, `batch` and `way` refuse work for an AI you ask for by name whose program is not on this
  machine before anything is written, claimed or paid** (#1658; `ccx discuss`: #1663): `ccx run --to gemini` without
  gemini answered with an error but left a run that said `running` with nobody working on it. Now no run is made and a
  one-time approval stays usable; with `--bg`, when its number was given already, the run is closed as `refused` with
  the same sentence. `ccx way` asks for every step before the first one, and `ccx batch` leaves the task out
  (`refused: not_installed`), runs the others and exits 2. A stronger rung of ccx's own choosing whose program is not
  here is passed over (`rungs_not_installed` in the run's record names it).
