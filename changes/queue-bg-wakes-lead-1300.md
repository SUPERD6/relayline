- `ccx q run --bg` tells the lead that started it when the batch ends, in one line: what is done, what failed, what is
  still open and what to do next (#1300). It uses the same way as `ccx run --bg` (Claude Code's inbox, else the lead's next
  turn) and the same switch (`wake.enabled`); one line for the whole batch. What was done is in
  `.ccx/queue/last-wake.json`. Before, pieces that wait for the lead's `ccx q accept` stayed where they were until the person said something.
