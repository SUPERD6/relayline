- The level set for one project (`ccx autonomy set LEVEL --project NAME`) no longer depends on the list of projects
  alone: ccx also writes down which folder it is for. When the list is not there, the level still counts in that
  folder; while it is there but cannot be read, every project counts as L0, as before. A level set before this version
  has no folder beside it: until the list is back (`ccx projects scan`), the strictest one of those counts everywhere,
  and what is refused says so; `ccx doctor` says it too. Who set no level for a project notices nothing in the
  terminal when the list is gone. To write the folder down for a level that is there already, set it once more. A
  level stays with its folder when a scan leaves the project out, and `ccx autonomy set` then still takes the name.
  When a project is listed under another name, or another project gets its name, a level set before can only make it
  stricter; set it once more for a looser one. Setting a level never makes the one of another folder that is there
  looser. A linked worktree has the level of its repository. `ccx autonomy merge RUN --project NAME` goes by the level
  of the project the run was in as well.
- Jobs through MCP wait for the person while the list of projects is there but cannot be read, or is gone although a
  level was set for a project: ccx cannot tell then whether the folder has rules or a level of its own.
