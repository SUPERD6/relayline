- `ccx uninstall --apply` also takes back the skill links and MCP servers that `ccx sync` made in the other tool, gives a
  settings file that holds nothing new its old layout back, and leaves a hook of the person's that stands in one group
  with ccx's. A link or server changed since, or one an older ccx made without a record, stays and is named. A link nobody
  noted was removed before when it led to a skill of ccx's (#2109).
