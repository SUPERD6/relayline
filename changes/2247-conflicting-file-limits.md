- A request to edit a named file stays read-only if the same request also protects that file or its folder.
  This includes quoted names, a rename and a list of files. An explicit `--mode` still takes priority (#2247).
