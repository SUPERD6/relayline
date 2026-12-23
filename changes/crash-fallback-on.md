- **A job whose agent stops dead goes on with another vendor's by default, between Claude and Antigravity.**
  `defaults.crash_fallback` is now `["claude", "antigravity"]` (was `false`) and takes agent names; `true` means every
  agent and `false` none. Antigravity takes over only when `tiers.toml` has a model for it at the job's tier or above;
  as shipped there is none, so until you add one jobs move from Antigravity to Claude only. Codex is not named until
  it was tried for real. After one took over from the other, both have usually written part of the change, and a
  review by either is then marked not independent. A `tiers.toml` row that was only meant to make Antigravity a
  reviewer now lets it take over jobs of that tier or below as well. Back to before: `ccx config set
  defaults.crash_fallback false`.
- With it on, a quota stop also changes: the agents named are asked as well as Claude and Codex, by what is known of
  their quota now, and one nearly out of quota is tried when no other can go on; one without a usable model at the
  job's tier (`security.allowed_models` counts) goes on with one of a higher tier instead of stopping; and a review's
  fix round moves when the agent writing it is named.
- Before a job moves to another agent, git settings and hooks are looked at once more; if they changed, nobody is
  started, and the receipt says that a person has to look, not that the quota is used up.
- After a job moved to another agent or model in a session of its own, its review is no longer told that files the
  last one did not name may be another session's, unless the first one is known to have changed nothing: it may have
  written them. The review may then call files that really are another session's out of scope, as before #832;
  `--worktree` keeps them apart.
- `ccx doctor` says when `defaults.crash_fallback` was written by hand with a name ccx does not know or a wrong value.
