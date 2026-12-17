- A sub-agent that ended itself while processes it started still run now counts as still running for `ccx resume` and
  `ccx stop` on Windows and macOS too (#1236; Linux was done in #1240). macOS: the other members of the process group
  its number names, read through libproc (written without a Mac to run it on; checked in CI on main only). Windows has
  no group to ask for, so ccx follows the parent each process names (still named after that parent has ended), from the
  recorded sub-agent (its recorded start is needed) down through parents that are still running, and keeps a process
  only when it began after its parent did; while another process holds the sub-agent's number, only what began before
  that process did. Before, `ccx resume` went on beside them and `ccx stop` said "nothing to stop". A number can be
  reused, and a process whose own parent has ended too is not linked any more, so these are only ever named, never
  ended: `ccx resume` exits 3 and lists them (number, program, start; at most 10), `ccx stop` ends nothing and its
  answer's `left_running.others` lists them, and `ccx resume <run_id> --not-agent <the sub-agent's number>` goes on
  once they were looked at. Linux's message now lists the processes in the group the same way. No command, option or
  config key was added; with nothing left running the output, exit codes and timing are as before. Checked on Windows
  with real processes; not on a Mac.
