- Changed: whoever goes on with a handoff is asked to say first, in one line, how far the work got and what is next (at the
  session start, in a conversation that is already open, and in `ccx handoff --print`); the notice on a stop mid-task asked it already.
- Changed: `ccx handoff` no longer gives a line to paste (`paste`) when the other tool's new conversation is shown the handoff at
  its start; `reaches` says so instead, and what to say where it does not come up (the start hook is off, or an old Antigravity
  conversation, #1829). `paste` stays for a tool without such a start: dsh, gemini, Antigravity where that hook has not run.
- Fixed: the command a receipt gives to go on after a crash leaves out a folder or a check whose signs a `ccx.cmd` would read
  differently, as the lines of `--carry-on` do.
