- On Windows, `ccx undo --apply` holds the recovery folders in place while saving tracked files and files
  that exist only in the Git index. It supports long backup paths and keeps earlier copies intact. If a copy
  fails, undo reports the affected file and leaves its working content and index entry in place (#1471).
