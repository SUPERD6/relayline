- **The first change of a project is asked about, once.** Before an AI changes files in a project for the first time, ccx asks the
  person: at a terminal, in the plan on a page, or with a line to type (`ccx held "FOLDER" --kind first --ok`) for an AI that
  leads (also for a page that it opened), a queue or an MCP connection. Outside git a yes counts for the folders below, too, but not for all of the
  home folder. After a yes that project is not asked about again. Projects in use already count as agreed.
- With the person check on, a higher cap for a job that goes on, or for a new one above the `[run]` caps, asks in the Windows Hello
  window before the job starts (`ccx run`, `ccx resume`, `ccx way`), as `ccx q budget` and `ccx config set` do. When nobody answers,
  what the AI asked for is listed under "waiting for you". The same for a sub-agent that asks for a higher cap.
- `ccx autonomy --project NAME set L2` means that project, as `ccx autonomy set L2 --project NAME` does; two different names are refused.
- The file that says where the hub is may start with a byte order mark. When it cannot be read, no AI is started until it is put
  right or `CCX_HUB` is set; before, ccx went by the default hub.
