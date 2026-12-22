- **Work named for an AI whose program is not on this machine is refused before anything is written** (#1658):
  `ccx run --to gemini` without gemini answered with an error but left a run that said `running` with nobody working
  on it. Now no run is made; with `--bg`, which has given its number already, the run is closed as `refused` with the
  same sentence. A stronger rung of ccx's own choosing whose program is not here is passed over instead of breaking
  the run off (`rungs_not_installed` in the run's record names it). One question for every caller:
  `runners.missing(agent)`.
