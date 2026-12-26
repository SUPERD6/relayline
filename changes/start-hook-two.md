- fix: a session start that is cut off at its time limit no longer loses new memory notes: shared and project notes are
  marked as seen only once they are in the saved output, as handoffs already were. A cut costs a repeat at the next
  start (#2016).
- fix: a session hook that notices by itself that its time is over leaves a line in `ccx/hook-timeouts.jsonl` too, and
  `ccx doctor` counts it. Both kinds of line now say for which tool the hook ran and which parts were left out; the
  limit stays 2 s (#2017, #1967).
