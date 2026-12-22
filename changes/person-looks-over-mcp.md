- When a repository's own settings keep a job from starting, ccx now says so in a few plain lines for you: which files, what
  they start, and one line to copy that works from any folder (where its name allows that). They come in your language (`ui.lang`, else that of the
  task), last in a terminal, as `for_the_person` in the result (`run`, `resume`, `ask`, `batch`, `q run`, `way`), on the page of
  `ccx ui` and in the answer of the MCP job tools, which say `needs the person` instead of `not started`. The headline is
  `WAITING_FOR_YOU`, not `FAILED`, unless an attempt was made before: then its result stays and the lines follow. For the
  queue it is not one of a piece's failures. `ccx held --lang zh|en` asks in that language. A job that changed such
  settings says so there too, and the docs say which callers `ccx held --ok` recognises as an AI.
