- `ccx undo`, the review and the "did the run change anything" checks no longer take a file that was untracked before a
  run for one the run made, when its name starts with a space, holds U+2028 / U+0085, or is not ASCII (#980, #979).
  The run-start list of untracked files is read with `-z` instead of trimmed text split into lines, and every reader
  compares real names, so `core.quotepath` no longer matters. Undo records written by an older ccx (non-ASCII names
  C-quoted) are read as before; a name that is not UTF-8 is still refused with a reason (#982 is unchanged).
