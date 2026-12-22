- **A Claude sub-agent's file tools can be kept to the task's repository (experimental, off).** `ccx config set
  claude_subagent.stay_in_folder true`: Read, Grep, Glob, Write and Edit no longer take a path outside it; `also_read`
  names folders that stay readable. Not a sandbox: a program Claude starts still reaches what you can.
