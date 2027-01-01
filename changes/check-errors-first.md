- Fixed: when ccx's own `--check` fails, the next attempt in the same session is now told the lines of the output that
  look like errors, in front of its end. Before, it got the last 400 characters only, which for pytest or node are
  mostly test names and totals: in 251 saved logs of failed CI jobs they held a real error in 155, now in all of them
  (455 newer logs: 83, now all; see docs/research/2027-01-01-check-errors.md). The reviewer, the follow-up of merged
  small tasks, a relay to another agent, `ccx show` and the MCP job view get them too (`errors` in the record of a
  check), also of a check that ended with exit code 0 while its report says that a test failed. At most about 400
  characters more, and nothing for a check that passed. No real sub-agent was run, so fewer retries is not measured.
  Refs #2357.
