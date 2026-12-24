- **Changed default:** a Codex sub-agent that may edit files writes in the folder of its task and the temporary folder
  and has no network, also when your own Codex `config.toml` opens the network or other folders for your sessions. ccx
  says so at the start when your config opens more, and `ccx doctor` has a line on it.
- For a task that has to install or download something: `ccx config set codex_subagent.write_reach network` (the
  project's files, with network); `config` brings back what your `config.toml` opens. What you wrote yourself in
  `[permissions.codex] write` or in a provider's `args` still outranks both. `ccx relay continue --to codex` follows
  the same setting.
- `ccx doctor --codex-lead` no longer tells you to open the network and ccx's folder for every Codex session: it gives
  a command that opens them for the lead alone. The Windows advice no longer names a `[profiles.lead]` table, with which
  codex-cli 0.180 does not start.
- A wrong value for the setting stops a run before a worktree or a record is made. With `security.credential_guard` on,
  the permission profile that ccx gives Codex says that the network is off (on with `network`) and has a name
  of its own in every run.
