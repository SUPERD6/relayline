- **A Claude sub-agent's file tools can be kept to the task's repository (experimental, off).** `ccx config set
  claude_subagent.stay_in_folder true`: Read, Grep, Glob, Write and Edit no longer take a path outside it; `also_read` in
  tiers.toml names folders that stay readable. When something else opens more, the run says `partly` or `off` and why. Not a
  sandbox: a program Claude starts still reaches what you can.
