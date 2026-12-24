- The level set for one project (`ccx autonomy set LEVEL --project NAME`) no longer depends on the list of projects alone:
  ccx also writes down which folder it is for. When the list is not there or cannot be read, the level still counts in
  that folder. A level set before this version has no folder beside it: until the list is back (`ccx projects scan`),
  the strictest one of those counts everywhere, and what is refused says so; `ccx doctor` says it too. Who set no level
  for a project notices nothing in the terminal. To write the folder down for a level that is there already, set it
  once more. The same holds for a project that a scan leaves out or lists under another name.
- Jobs through MCP wait for the person while the list of projects is there but cannot be read, or is gone although a
  level was set for a project: ccx cannot tell then whether the folder has rules or a level of its own.
