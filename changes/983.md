- refactor(config): what a `ccx config set` key accepts is now declared with the key in `SETTINGS` (`ccx/config.py`,
  `Setting(..., choices=, before=, after=)`) instead of a chain of per-key branches in `set_setting`. No key, default,
  accepted value, stored value, error message or output changed; a new test records every key's accepted and rejected
  values (#919).
