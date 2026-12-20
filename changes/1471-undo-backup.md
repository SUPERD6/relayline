- On Windows, `ccx undo --apply` holds the recovery folders in place while saving tracked files and files
  that exist only in the Git index. It supports long backup paths and long source paths that Git can handle.
  Before restoring a file, undo verifies the identity of its backup and, for a symbolic link, the link text.
  It keeps earlier copies intact. If inspection or backup fails, undo names the affected file and preserves
  its working content and index entry. This includes an index entry hidden by a blocked parent and both
  spellings of a case-only rename. After a conflict, undo can discard its own read-only copy without changing
  file attributes and reports temporary folders it could not remove (#1471).
