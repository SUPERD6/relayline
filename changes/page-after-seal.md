- Faults of the pages and of what the AIs read, found in a review of all code; each was made to fail by a test first:
  - `ccx ui`: a queue piece that is being worked on is listed and can be stopped (#2110); a record that was locked once is
    read again, in the list and in the count of what waits (#2111); one conversation that gave work in two projects is two tasks (#2112); a piece split between two AIs
    no longer stops the refresh (#2113).
  - A run that stopped with a question asks it in `ccx now`, on the workbench and on the pages, with the command that
    answers it, instead of "blocked" and "try again" (#2122). In the shared interface and the chat page a question stays
    until it is answered, not seven days (#2123).
  - The chat page asks about "no review" in the middle of a task instead of taking it as an order (#2115).
  - The page for desktop helpers tells what waits for you and is no run, and says "at most" for a budget of which some cost
    is not known (#2116).
  - Shared interface: what a cut-off step surely cost is in `usd` and the step still counts in `unpriced` (#2119). The `diff`
    of a job has only the files the job changed, and says above it when the folder was edited since (#2120).
  - MCP: a new note is given in full; in the list, where a long one is cut, stands which `since` gives all of it (#2121).
  - `ccx sum -- git diff --name-only` (or `--stat`) gives the names instead of "0 files changed" (#2117). The preview of
    `ccx discuss` counts the answers that may be asked for once more (#2118).
  - Demos start no late review, and handing a job over works in them (#2114).
  - A reply that may not have reached the board: the reason stands at the end of the sentence, where another language does not
    break it.
  - The change of a job that ran in a folder of the repository: its files outside that folder are in it too, and new ones
    there that git does not track are named. `ccx now` no longer lists a question about work that was accepted since.
- Kept: every command and option as it was.
