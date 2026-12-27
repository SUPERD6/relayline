- `ccx undo` puts the files back byte for byte. Where git changes line ends (`core.autocrlf`, which Git for Windows often has on, or `eol=` in a
  `.gitattributes`), an undo gave a file with LF back with CRLF, and `git status` did not show it. A write run now notes at its start how the files
  were on disk (a file that has both kinds is kept as it is), and the undo writes that and compares it. Files it cannot vouch for (undone from a run
  started by an older ccx, or written by a filter such as git-lfs) are back too, and are named: `not_compared`.
- The chat page says that the files are as they were before only when every file was compared (`as_before` in `ccx api`); else it says that the changes
  are taken back.
- What `ccx undo` keeps in `.ccx/undo/` no longer shows up in `git status` of a project that does not ignore `.ccx/`.
