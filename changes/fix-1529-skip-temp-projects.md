- `ccx projects scan` no longer lists temporary folders: anything under the system temp folder (unless a root is
  itself inside it), `pytest-of-*`, and folders named `tmp` plus 8 characters with a digit. New `projects.exclude`
  (absolute paths) leaves out more folders. Entries already in the catalog go away at the next scan (#1529).
