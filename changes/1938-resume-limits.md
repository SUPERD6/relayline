- `ccx resume` keeps the run's sub-agent limit, `--no-escalate` and `--context off` across manual follow-ups too.
  Use `--subagents auto|off|N` (`--no-subagents` means off), `--auto-escalate` to restore the configured policy,
  or `--context auto|on|off` to change them. `ccx run --after` keeps `--no-escalate` too. Follow-ups tell the same
  session when the sub-agent rule changes. Only native Codex gets the numeric limit. Claude gets an on/off switch. A
  sub-agent budget saved only in an older run's `held_to` counts for both inheritance and the check before a raise.
  Experimental, fake CLIs only (#1938).
