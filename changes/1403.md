- The project is renamed from relayline to relayo (#1384): the PyPI package, the Claude Code / Codex plugin and its
  marketplace are now `relayo`, and the links point at `SUPERD6/relayo`. The `ccx` command, `~/.ccx` and the `CCX_*`
  variables stay. An install made under the old name is still found (`ccx doctor`, `ccx sync`, `ccx setup`) and gets
  the commands that move it over: `pipx uninstall relayline` then `pipx install relayo`, and for the plugin, removing
  the old marketplace (in Codex also `codex plugin remove relayline@relayline`) before installing `relayo`.
