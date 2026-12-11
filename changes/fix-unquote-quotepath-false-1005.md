- `ccx undo` and the other readers of an undo record now read a file name back correctly when the record was written by
  an older ccx under `core.quotepath=false` (non-ASCII characters left as they are inside the quotes, with an escaped
  double quote, backslash or control character): such a name used to turn into a different name without an error
  (#1005). Names in the other forms are read exactly as before.
