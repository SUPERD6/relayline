- When a repository's own settings keep a job from starting, ccx now says so in a few plain lines for you: which files, what
  they start, and one line to copy that works from any folder (where its name allows that). They come in your language
  (`ui.lang`, else that of the task): last in a terminal, as `for_the_person` in the results, in the answer of the MCP job
  tools, which say `needs the person` instead of `not started`, and on the page of `ccx ui`. The headline of such a job is
  `WAITING_FOR_YOU`, not `FAILED`. When an attempt or a review came before, that result stays and the lines follow it; a
  pipeline and a queue piece still count as failed and carry the lines along. `ccx held --lang zh|en` asks in that language.
  The `request_id` of a job of which nothing ran can be used again, also for another task.
  A job that changed such settings says so in the MCP answer too, and the docs say which callers `ccx held --ok` recognises
  as an AI.
