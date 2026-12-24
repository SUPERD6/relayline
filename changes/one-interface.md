- One interface for everybody who asks ccx or has it do things (on trial, docs/api.md): twelve calls, from `look` and `plan`
  to `accept` and `undo`, with one format written in one place (`ccx/data/api.json`). `ccx api v1 NAME '{...}' --trial`
  answers it on the command line and `POST /api/v1/NAME` in the server of `ccx ui`. The MCP tools are not on it yet.
- An answer names what ccx could not read, and somebody at another computer never gets a folder of this one.
- A job done in a copy can be taken into the project folder, undone, and brought back again through that interface.
