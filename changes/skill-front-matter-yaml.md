- The `project-manager` and `task-checkpoint` skills are offered to the model again in Claude Code. Their descriptions had a
  colon followed by a space in an unquoted YAML value, so the front matter could not be parsed and the skills were left
  out of the list the model picks from (seen with Claude Code 2.1.316; they still worked as slash commands). Not in any
  release: v0.8.2 does not have it. The meaning and the trigger words are the same; a test now checks that every
  `SKILL.md` has front matter a YAML parser reads.
