- `ccx doctor` now warns (`plugin version`) when the relayline plugin's bundled ccx and the running ccx are different
  versions: both write the same hub, hooks and Claude Code's Bash tool run the plugin copy, the terminal and Codex the
  pipx one. docs/install.md (and .zh.md) describe the drift. Detection only; pinning the plugin to a tag is still open
  (#661).
