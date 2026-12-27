- This repository's test suite tries the system temp folder when the configured one is inside a Git checkout or
  ccx project, keeping scratch queues out of that project. Pytest rejects an explicit temp base inside a project
  before clearing it, including with `--import-mode=importlib` (#2172).
