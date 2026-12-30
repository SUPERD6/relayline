- On Windows, ccx retries opening `settings.toml` when another command briefly blocks access during a save.
  A lasting denial or invalid TOML still fails normal configuration loading (#1363).
