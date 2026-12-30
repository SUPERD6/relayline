- Going on with a job by hand keeps what it was held to: the sub-agent limit, `--no-escalate` and `--context off`. `ccx resume`,
  `ccx run --after` and `ccx task resume` do so, and what was named last holds for the whole job, whichever of its runs is named.
  On `ccx resume` use `--subagents auto|off|N` (`--no-subagents` means off), `--auto-escalate` or `--context auto|on|off` to
  change them; `ccx run --after` takes `--subagents N` and `--context on`. Follow-ups tell the same session which sub-agent rule holds. Only native Codex gets the numeric limit. Claude
  gets an on/off switch. A sub-agent budget saved only in an older run's `held_to` counts for both inheritance and the check
  before a raise. Experimental, fake CLIs only (#1938).
