- Fixed: when ccx's own `--check` fails, the next attempt is now told the lines of the output that look like errors,
  in front of its end. Before, it got the last 400 characters only, which for pytest or node are mostly test names
  and totals: in 251 saved logs of failed CI jobs they held a real error in 155, now in all of them (455 newer logs:
  83, now all; see docs/research/2027-01-01-check-errors.md). The reviewer, the follow-up of merged small tasks, a
  relay to another agent, `ccx show` and the MCP job view get them too. At most about 400 characters more, and only
  when a check failed. The record of a check gains `errors`, also when it ended with exit code 0 and its report says that a
  test failed: the reviewer, a relay, `ccx show` and the MCP job view then get the error too. No real sub-agent was run, so fewer retries is not
  measured. Refs #2357.
