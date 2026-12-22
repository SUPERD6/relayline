- The `agent-delegate` and `task-split` skills (description, body and Chinese notes) now send "分工做" (split it up and get it done) to `project-manager`
  only when it is installed, and otherwise to the agent's own way of dispatching work; before, a client without
  `project-manager` was pointed at a skill it could not see (#1617). The descriptions of `agent-delegate`,
  `task-routing`, `task-split` and `task-checkpoint` are shorter (902 characters in all, now 664) and keep every
  trigger phrase and the "token saving alone" boundary; `tests/test_split_skill.py` checks both.
