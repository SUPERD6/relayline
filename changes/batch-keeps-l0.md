- `ccx batch` keeps to autonomy level L0, as a plain `ccx run` and `ccx q run` do: when a folder of the plan is at L0, nothing of
  the plan starts, reading work neither, and the answer says why, which tasks wait and what to do. After your yes: the same
  command with `--approved` (new). Before, `batch` did not look at the level. At L1 and L2 it goes as before.
