- One interface for everybody who asks ccx or has it do things (on trial, docs/api.md): twelve calls, from `look` and `plan`
  to `accept` and `undo`, with one format written in one place (`ccx/data/api.json`). `ccx api v1 NAME '{...}' --trial`
  answers it on the command line and `POST /api/v1/NAME` in the server of `ccx ui`. The MCP tools are not on it yet.
- An answer names what ccx could not read, and `look` lists all that waits for the person: also what an AI asked for
  that only they may do, a stop until they have looked, a work queue with lines ccx did not write, a question in an
  issue.
- A job done in a copy can be taken into the project folder, undone, and brought back again through that interface.
