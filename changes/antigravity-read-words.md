- A read-only Antigravity run is no longer told that it can search text, find files and list folders. It cannot: `agy`
  dropped those tools from its default set in 1.2.7, and commands are refused in a read run, so a review read large files
  from top to bottom until it was stopped for its usage. It is now told to go by the paths and line numbers it has and to
  open only the lines it needs, and to say what it could not find instead of calling it missing.
