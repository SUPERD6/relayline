- Experimental: `ccx run --carry-on TOOL[:SESSION] --to X`: X goes on, as a run, with a conversation of another tool's
  that stopped midway in this folder. Only one at a time in a folder: a second one is refused while the first is at work,
  also when that one's ccx was killed and its AI goes on alone. Nothing starts when it is not clear which conversation
  is meant, whether it has stopped (`--old-stopped`: you made sure), whether it was at work here (the session
  and `--cwd` both given: you know it was), or when a run has gone
  on with it already (`--again`). `ccx relay continue --launch` takes the same hold.
