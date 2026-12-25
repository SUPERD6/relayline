- The first command of another ccx version packs ccx's own data (ledger, memory, settings, MCP registry, skills) into
  `<hub>/ccx/backups/` before it does anything. A file that seems to hold a key stays out and is named. ccx never deletes a
  backup; one that cannot be made is said once and stops nobody, except a version that changes the format of the data. On as
  shipped, off with `ccx config set backup.before_upgrade false` ([docs](docs/backup.md)).
- `ccx setup --restore <pack>` puts it back, on the same computer or a new one: what is there is packed and kept aside first,
  the ledger keeps its rows, fourteen settings that let ccx or an AI do more, or have its work looked at less, come back only
  as far as both sides allow, limits you set there stay (docs/backup.md says which), and it lists what is left for you to fill in or log in to. Cut off half way, the next command finishes it.
