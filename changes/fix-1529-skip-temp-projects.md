- `ccx projects scan` no longer lists temporary folders: anything under the system temp folder (unless a root is
  itself inside it), `pytest-of-*`, and folders named `tmp` plus letters/digits. New `projects.exclude` leaves out
  more folders. Entries already in the catalog go away at the next scan (#1529).
