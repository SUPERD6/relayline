- `ccx setup --restore <pack>`: settings that are only written by hand in `tiers.toml` stay as they are on this computer or
  get stricter: `permissions.*`, `defaults.max_depth`, `defaults.namecheck`, `roles.defaults.*`, and how a provider is
  started, where it sends the work and what its models cost. Each one that was not taken from the backup is named, with what
  the backup had ([docs](docs/backup.md), "Putting it back").
