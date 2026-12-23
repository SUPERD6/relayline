- **A program of your own can give work over the MCP job tools** (`ccx_run` and the others, experimental), under a name of
  its own: `--actor home-brain`. The record says so (`asked_by`). ccx adds none of your shared notes and no pointer to
  your background index to its jobs, their reviews and what goes on from them (`shared_notes: left out`).
- **A job that needs you has an id and stays in the list.** `needs the person` now says what is to be decided (`decide`)
  and the step only you can take (`only_the_person`). `ccx_show` can wait for it, the same call sent again starts it under
  that id, and `ccx_decide` with `stop` withdraws it. A stop that comes as the job ends by itself no longer answers `stopped`.
- **The states of a job are a fixed list** (docs/mcp-jobs.md). New among them: `partial` where an AI said it did only part
  (it was shown as `done`), and `not started` for a job that ended before it began. The list of `ccx_show` uses them too.
- `ccx_show` takes `request_id`: what became of a call whose answer was lost, without sending the task again. The same
  call sent twice now answers with the job as it stands (`repeated`).
- The person is not asked about a job that ccx would turn down anyway; the answer says why at once.
