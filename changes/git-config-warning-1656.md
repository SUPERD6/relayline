- A write run whose repository's `.git/config` changed says so on its receipt: `git_config_changed` names the keys (never the values) and `needs_lead` asks to look at them. What `git push -u`, a tracking branch, a branch rename, a submodule or an editor writes there is left out. That is a warning: nothing is blocked and no result changes (#1656).
- When what changed makes git start a program by itself or read from another place (`core.hooksPath`, `core.fsmonitor`,
  `core.sshCommand`, `credential.helper`, an alias, a filter, diff or merge driver, `include.path`, `url.*.insteadOf` and
  the others in git's documentation), the run ends there: no check, no review, no takeover (`kind: env`, `git_held`), and
  ccx starts no git and no sub-agent in that repository until a person has looked and typed `ccx held --kind git --ok` in a
  terminal. The file is never changed back. A check
  that ccx runs outside a run, and a session started by `ccx relay continue`, are compared the same way. Another run at
  work there at the time ends the same way and keeps its receipt. `ccx q resume` waits for the yes too, so that a piece
  that had finished is not done again (#1656).
