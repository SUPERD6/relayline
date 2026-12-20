- On Windows, `ccx undo --apply` holds the recovery folders in place while saving tracked files and files
  that exist only in the Git index. It supports long backup paths and long source paths that Git can handle.
  It verifies each regular copy before restoring the file and keeps earlier copies intact. If inspection or
  backup fails, undo reports the affected file and preserves its working content and index entry. After a
  conflict, undo can discard its own read-only copy without changing file attributes and reports temporary
  folders it could not remove (#1471).
