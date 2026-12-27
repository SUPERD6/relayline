- With `[claude_subagent] skills = true` (the default) a Claude write run now sees and uses the project's skills and yours.
  Before, it was told of none: `Skill` was missing from the tools ccx names. A skill that gives itself tools or hooks is
  refused. This adds about 2,000 tokens to its first request, about 4,000 with 30 skills of your own (estimated from the
  text's length); `skills = false` turns it off. Read runs, the rungs with a small start and `[subagent] clean` are as before.
- With `[defaults] max_depth` above 1 a sub-agent that may delegate again is no longer told that it may not: its task says
  that it goes through `ccx run`, and how many levels are left. At the default, 1, the text is unchanged.
